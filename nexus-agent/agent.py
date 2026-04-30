import asyncio
import json
import logging
import os
import secrets
import socket
import stat
import time
import uuid
from contextlib import asynccontextmanager
from typing import Optional

import fcntl as fcntl_lib
import pty
import struct
import termios

from fastapi import FastAPI, HTTPException, Depends, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse, Response
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel
import httpx

AGENT_VERSION = "1.2.0"
CLAUDE_BIN = os.environ.get("CLAUDE_BIN", "/usr/local/bin/claude")
CODEX_BIN = os.environ.get("CODEX_BIN", os.path.expanduser("~/.local/bin/codex"))
DEFAULT_WORKDIR = os.environ.get("DEFAULT_WORKDIR", os.path.expanduser("~"))
HUB_URL = os.environ.get("HUB_URL", "").rstrip("/")

# ── Persistent identity ───────────────────────────────────────────────────────

_DATA_DIR = os.environ.get("AGENT_DATA_DIR", os.path.join(os.path.expanduser("~"), ".config", "nexus-agent"))
_CONFIG_FILE = os.path.join(_DATA_DIR, "agent_config.json")


def _load_or_create_identity() -> dict:
    try:
        os.makedirs(_DATA_DIR, exist_ok=True)
    except OSError:
        pass
    if os.path.exists(_CONFIG_FILE):
        try:
            with open(_CONFIG_FILE) as f:
                return json.load(f)
        except Exception:
            pass
    config = {"token": secrets.token_hex(32), "node_id": str(uuid.uuid4())}
    try:
        with open(_CONFIG_FILE, "w") as f:
            json.dump(config, f)
    except OSError:
        pass
    return config


_identity = _load_or_create_identity()

AGENT_TOKEN = os.environ.get("AGENT_TOKEN") or _identity["token"]
NODE_ID = os.environ.get("NODE_ID") or _identity["node_id"]
AGENT_NAME = os.environ.get("AGENT_NAME") or socket.gethostname()
AGENT_PUBLIC_URL = os.environ.get("AGENT_PUBLIC_URL", "").rstrip("/")


async def _auto_register():
    if not HUB_URL or not AGENT_PUBLIC_URL:
        logging.warning(f"Auto-register skipped: HUB_URL={HUB_URL!r} AGENT_PUBLIC_URL={AGENT_PUBLIC_URL!r}")
        return
    payload = {"name": AGENT_NAME, "url": AGENT_PUBLIC_URL, "token": AGENT_TOKEN}
    for attempt in range(5):
        await asyncio.sleep(attempt * 3)
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(f"{HUB_URL}/api/nodes", json=payload)
                if resp.status_code == 200:
                    logging.info(f"Registered with Hub at {HUB_URL}")
                    return
                logging.warning(f"Auto-register attempt {attempt + 1} failed: HTTP {resp.status_code} {resp.text[:200]}")
        except Exception as e:
            logging.warning(f"Auto-register attempt {attempt + 1} failed: {e!r}")
    logging.error("Auto-registration failed after 5 attempts")


@asynccontextmanager
async def lifespan(app: FastAPI):
    asyncio.create_task(_auto_register())
    asyncio.create_task(_cleanup_old_tasks())
    yield


app = FastAPI(lifespan=lifespan)
security = HTTPBearer()


class _TaskState:
    def __init__(self):
        self.events: list[str] = []
        self.done: bool = False
        self.queue: asyncio.Queue = asyncio.Queue()
        self.created_at: float = time.monotonic()


_task_states: dict[str, _TaskState] = {}
processes: dict[str, asyncio.subprocess.Process] = {}

TASK_TTL = 3600


def _get_or_create_task(task_id: str) -> _TaskState:
    if task_id not in _task_states:
        _task_states[task_id] = _TaskState()
    return _task_states[task_id]


async def task_push(task_id: str, data: str):
    state = _task_states.get(task_id)
    if state:
        state.events.append(f"data: {data}\n\n")
        state.queue.put_nowait("new")


async def task_set_done(task_id: str):
    state = _task_states.get(task_id)
    if state:
        state.done = True
        state.queue.put_nowait("done")


async def _cleanup_old_tasks():
    while True:
        await asyncio.sleep(600)
        cutoff = time.monotonic() - TASK_TTL
        stale = [tid for tid, s in _task_states.items() if s.done and s.created_at < cutoff]
        for tid in stale:
            _task_states.pop(tid, None)


def require_auth(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not AGENT_TOKEN:
        raise HTTPException(status_code=500, detail="Agent token not configured")
    if credentials.credentials != AGENT_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid token")
    return credentials


def _normalize_codex_event(line: str):
    try:
        ev = json.loads(line)
    except Exception:
        return None, None, None, False

    event_type = ev.get("type")
    if event_type == "thread.started":
        thread_id = ev.get("thread_id")
        if thread_id:
            return json.dumps({"type": "system", "session_id": thread_id}), None, thread_id, False
    elif event_type == "item.completed":
        item = ev.get("item") or {}
        if item.get("type") == "agent_message" and item.get("text"):
            msg = {"role": "assistant", "content": [{"type": "text", "text": item["text"]}]}
            return json.dumps({"type": "assistant", "message": msg}), item["text"], None, False
    elif event_type == "error":
        return json.dumps({"type": "error", "message": ev.get("message", "Codex error")}), None, None, False
    elif event_type == "turn.failed":
        err = (ev.get("error") or {}).get("message", "Codex turn failed")
        return json.dumps({"type": "error", "message": err}), None, None, False
    elif event_type == "turn.completed":
        return None, None, None, True
    return None, None, None, False


def _filter_codex_stderr(stderr_text: str, session_id: str) -> str:
    lines = []
    for raw_line in stderr_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line == "Reading additional input from stdin...":
            continue
        if session_id and f"failed to record rollout items: thread {session_id} not found" in line:
            continue
        lines.append(line)
    return "\n".join(lines)


def _build_task_cmd(provider: str, message: str, workdir: str, session_id: str):
    if provider == "codex":
        base = [
            CODEX_BIN, "exec",
            "--json",
            "--skip-git-repo-check",
            "--dangerously-bypass-approvals-and-sandbox",
            "-C", workdir,
        ]
        if session_id:
            return [
                CODEX_BIN, "exec", "resume",
                "--json",
                "--skip-git-repo-check",
                "--dangerously-bypass-approvals-and-sandbox",
                session_id,
                message,
            ]
        return base + [message]

    cmd = [
        CLAUDE_BIN, "-p", message,
        "--dangerously-skip-permissions",
        "--output-format", "stream-json",
        "--verbose",
    ]
    if session_id:
        cmd.extend(["--resume", session_id])
    return cmd


async def run_task(task_id: str, message: str, workdir: str, session_id: str, provider: str):
    result_text = "Task completed"
    provider_session_id = session_id
    saw_assistant_output = False
    provider = provider if provider in {"claude", "codex"} else "claude"
    cwd = workdir if os.path.isdir(workdir) else DEFAULT_WORKDIR
    cmd = _build_task_cmd(provider, message, cwd, session_id)
    turn_completed = False
    codex_is_resume = provider == "codex" and bool(session_id)

    async def push(data: str):
        await task_push(task_id, data)

    try:
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            env={**os.environ},
            limit=4 * 1024 * 1024,
        )
        processes[task_id] = process

        async for raw in process.stdout:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue

            if provider == "codex":
                normalized, latest_text, discovered_session_id, codex_turn_completed = _normalize_codex_event(line)
                if normalized:
                    await push(normalized)
                if latest_text:
                    saw_assistant_output = True
                    result_text = latest_text[:100]
                if discovered_session_id:
                    provider_session_id = discovered_session_id
                if codex_turn_completed:
                    turn_completed = True
                    if codex_is_resume and process.returncode is None:
                        process.kill()
            else:
                await push(line)
                try:
                    ev = json.loads(line)
                    if ev.get("type") == "result" and ev.get("result"):
                        result_text = ev["result"][:100]
                    if ev.get("type") == "assistant":
                        saw_assistant_output = True
                except Exception:
                    pass

        stderr = await process.stderr.read()
        if stderr:
            err = stderr.decode("utf-8", errors="replace").strip()
            if provider == "codex":
                err = _filter_codex_stderr(err, provider_session_id)
            if err and not (provider == "codex" and saw_assistant_output):
                await push(json.dumps({"type": "error", "message": err}))
        if process.returncode is None:
            try:
                await asyncio.wait_for(process.wait(), timeout=5 if turn_completed else 15)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()

    except Exception as e:
        await push(json.dumps({"type": "error", "message": str(e)}))

    finally:
        processes.pop(task_id, None)
        if provider == "codex":
            await push(json.dumps({"type": "result", "result": result_text, "session_id": provider_session_id}))
        await push(json.dumps({"type": "done"}))
        await task_set_done(task_id)


@app.get("/api/health")
async def health():
    return {"node_id": NODE_ID, "name": AGENT_NAME, "version": AGENT_VERSION, "status": "online"}


class ChatRequest(BaseModel):
    message: str
    workdir: str = DEFAULT_WORKDIR
    session_id: str = ""
    provider: str = "claude"


@app.post("/api/chat")
async def chat(req: ChatRequest, _auth=Depends(require_auth)):
    task_id = str(uuid.uuid4())
    _get_or_create_task(task_id)
    asyncio.create_task(run_task(task_id, req.message, req.workdir, req.session_id, req.provider))
    return {"task_id": task_id}


@app.get("/api/stream/{task_id}")
async def stream_task(task_id: str, _auth=Depends(require_auth)):
    state = _task_states.get(task_id)
    if not state:
        return Response(status_code=404)

    async def generate():
        idx = 0
        while True:
            while idx < len(state.events):
                yield state.events[idx]
                idx += 1

            if state.done:
                break

            try:
                await asyncio.wait_for(state.queue.get(), timeout=30)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class AbortRequest(BaseModel):
    proc_id: str


@app.post("/api/abort")
async def abort(req: AbortRequest, _auth=Depends(require_auth)):
    proc = processes.pop(req.proc_id, None)
    if proc:
        try:
            proc.kill()
        except Exception:
            pass
    await task_set_done(req.proc_id)
    return {"ok": True}


@app.get("/api/files")
async def list_files(path: str = DEFAULT_WORKDIR, _auth=Depends(require_auth)):
    real = os.path.realpath(path)
    home = os.path.expanduser("~")
    if not real.startswith(home):
        real = home
    try:
        entries = []
        for name in sorted(os.listdir(real)):
            full = os.path.join(real, name)
            try:
                st = os.stat(full)
                is_dir = stat.S_ISDIR(st.st_mode)
                entries.append({
                    "name": name,
                    "type": "dir" if is_dir else "file",
                    "size": None if is_dir else st.st_size,
                    "modified": int(st.st_mtime),
                    "hidden": name.startswith("."),
                })
            except OSError:
                continue
        entries.sort(key=lambda x: (x["type"] == "file", x["name"].lower()))
        return {"path": real, "entries": entries}
    except PermissionError:
        return {"path": real, "entries": [], "error": "Permission denied"}


class MkdirRequest(BaseModel):
    path: str
    name: str


@app.post("/api/mkdir")
async def mkdir(req: MkdirRequest, _auth=Depends(require_auth)):
    home = os.path.expanduser("~")
    parent = os.path.realpath(req.path)
    if not parent.startswith(home):
        return Response(status_code=403)
    name = req.name.strip().replace("/", "").replace("\0", "")
    if not name:
        return {"ok": False, "error": "Name cannot be empty"}
    new_dir = os.path.join(parent, name)
    try:
        os.makedirs(new_dir, exist_ok=True)
        return {"ok": True, "path": new_dir}
    except Exception as e:
        return {"ok": False, "error": str(e)}


CLAUDE_SESSIONS_DIR = os.path.join(os.path.expanduser("~"), ".claude", "projects")
CODEX_SESSIONS_DIR = os.path.join(os.path.expanduser("~"), ".codex", "sessions")


def _tail_lines(path: str, size: int = 16384) -> str:
    st = os.stat(path)
    with open(path, "rb") as f:
        f.seek(max(0, st.st_size - size))
        return f.read().decode("utf-8", errors="replace")


def _extract_claude_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        return "\n".join(p for p in parts if p)
    return ""


def _list_claude_sessions() -> list:
    sessions = []
    if not os.path.isdir(CLAUDE_SESSIONS_DIR):
        return sessions
    for proj_dir in os.listdir(CLAUDE_SESSIONS_DIR):
        proj_path = os.path.join(CLAUDE_SESSIONS_DIR, proj_dir)
        if not os.path.isdir(proj_path):
            continue
        for fname in os.listdir(proj_path):
            if not fname.endswith(".jsonl"):
                continue
            session_id = fname[:-6]
            fpath = os.path.join(proj_path, fname)
            try:
                st = os.stat(fpath)
                last_prompt = ""
                tail = _tail_lines(fpath, 8192)
                for line in reversed(tail.splitlines()):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        d = json.loads(line)
                    except Exception:
                        continue
                    if d.get("type") == "last-prompt":
                        last_prompt = d.get("lastPrompt", "")
                        break
                if last_prompt:
                    sessions.append({
                        "session_id": session_id,
                        "last_prompt": last_prompt,
                        "modified": int(st.st_mtime),
                        "source": "claude",
                        "source_label": "Claude",
                    })
            except Exception:
                continue
    return sessions


def _list_codex_sessions() -> list:
    sessions = []
    if not os.path.isdir(CODEX_SESSIONS_DIR):
        return sessions
    for root, _, files in os.walk(CODEX_SESSIONS_DIR):
        for fname in files:
            if not fname.endswith(".jsonl"):
                continue
            fpath = os.path.join(root, fname)
            try:
                st = os.stat(fpath)
                session_id = ""
                last_prompt = ""
                cwd = ""
                with open(fpath, "r", errors="replace") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            d = json.loads(line)
                        except Exception:
                            continue
                        if d.get("type") == "session_meta":
                            payload = d.get("payload") or {}
                            session_id = payload.get("id", "")
                            cwd = payload.get("cwd", "")
                        elif d.get("type") == "response_item":
                            payload = d.get("payload") or {}
                            if payload.get("type") == "message" and payload.get("role") == "user":
                                for block in payload.get("content") or []:
                                    if block.get("type") in ("input_text", "text") and block.get("text"):
                                        last_prompt = block["text"]
                                        break
                        if session_id and last_prompt:
                            break
                if session_id and last_prompt:
                    sessions.append({
                        "session_id": session_id,
                        "last_prompt": last_prompt,
                        "modified": int(st.st_mtime),
                        "cwd": cwd,
                        "source": "codex",
                        "source_label": "Codex",
                    })
            except Exception:
                continue
    return sessions


def _find_claude_session_file(session_id: str) -> Optional[str]:
    if not os.path.isdir(CLAUDE_SESSIONS_DIR):
        return None
    projects_real = os.path.realpath(CLAUDE_SESSIONS_DIR)
    for proj_dir in os.listdir(CLAUDE_SESSIONS_DIR):
        fpath = os.path.join(CLAUDE_SESSIONS_DIR, proj_dir, session_id + ".jsonl")
        real = os.path.realpath(fpath)
        if not real.startswith(projects_real):
            continue
        if os.path.exists(real):
            return real
    return None


def _find_codex_session_file(session_id: str) -> Optional[str]:
    if not os.path.isdir(CODEX_SESSIONS_DIR):
        return None
    suffix = f"-{session_id}.jsonl"
    for root, _, files in os.walk(CODEX_SESSIONS_DIR):
        for fname in files:
            if fname.endswith(suffix):
                return os.path.join(root, fname)
    return None


def _load_claude_history(path: str) -> list:
    messages = []
    with open(path, "r", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            t = d.get("type")
            if t == "user":
                text = _extract_claude_text((d.get("message") or {}).get("content", ""))
                if text:
                    messages.append({"role": "user", "text": text})
            elif t == "assistant":
                blocks = []
                for block in (d.get("message") or {}).get("content", []):
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "text" and block.get("text"):
                        blocks.append({"type": "text", "text": block["text"]})
                    elif block.get("type") == "tool_use":
                        blocks.append({"type": "tool_use", "name": block.get("name", ""), "input": block.get("input", {})})
                if blocks:
                    messages.append({"role": "assistant", "blocks": blocks})
    return messages


def _load_codex_history(path: str) -> list:
    messages = []
    with open(path, "r", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("type") != "response_item":
                continue
            payload = d.get("payload") or {}
            if payload.get("type") != "message":
                continue
            role = payload.get("role")
            content = payload.get("content") or []
            if role == "user":
                parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") in ("input_text", "text")]
                text = "\n".join(p for p in parts if p)
                if text:
                    messages.append({"role": "user", "text": text})
            elif role == "assistant":
                blocks = []
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") in ("output_text", "text") and block.get("text"):
                        blocks.append({"type": "text", "text": block["text"]})
                if blocks:
                    messages.append({"role": "assistant", "blocks": blocks})
    return messages


@app.get("/api/sessions")
async def list_sessions(_auth=Depends(require_auth)):
    try:
        sessions = _list_claude_sessions() + _list_codex_sessions()
        sessions.sort(key=lambda x: x["modified"], reverse=True)
        return {"sessions": sessions}
    except Exception as e:
        return {"sessions": [], "error": str(e)}


@app.get("/api/session/history")
async def session_history(session_id: str, source: str = "claude", _auth=Depends(require_auth)):
    try:
        if source == "codex":
            path = _find_codex_session_file(session_id)
            if not path:
                return Response(status_code=404)
            return {"messages": _load_codex_history(path)}
        if source != "claude":
            return Response(status_code=400)
        path = _find_claude_session_file(session_id)
        if not path:
            return Response(status_code=404)
        return {"messages": _load_claude_history(path)}
    except Exception as e:
        return {"messages": [], "error": str(e)}


# ── Terminal ──────────────────────────────────────────────────────────────────
_terminal_sessions: dict = {}
_MAX_SCROLLBACK = 64 * 1024

async def _term_reader(session_id: str):
    sess = _terminal_sessions.get(session_id)
    if not sess:
        return
    loop = asyncio.get_running_loop()
    fd = sess['master_fd']
    while True:
        fut = loop.create_future()
        def _cb(fd=fd, f=fut):
            loop.remove_reader(fd)
            if not f.done(): f.set_result(None)
        loop.add_reader(fd, _cb)
        try:
            await asyncio.wait_for(fut, timeout=30)
        except asyncio.TimeoutError:
            pass
        if session_id not in _terminal_sessions:
            break
        try:
            data = os.read(fd, 4096)
        except OSError:
            _terminal_sessions.pop(session_id, None)
            break
        sess['scrollback'] = (sess['scrollback'] + data)[-_MAX_SCROLLBACK:]
        for w in sess['waiters']:
            w.set()

@app.websocket("/ws/terminal")
async def terminal_ws(websocket: WebSocket):
    await websocket.accept()
    loop = asyncio.get_running_loop()
    params = dict(websocket.query_params)
    session_id = params.get('session_id', '')
    sess = _terminal_sessions.get(session_id) if session_id else None
    if not sess:
        session_id = str(uuid.uuid4())
        master_fd, slave_fd = pty.openpty()
        fcntl_lib.ioctl(master_fd, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 80, 0, 0))
        home = os.path.expanduser('~')
        shell = os.environ.get('SHELL', '/bin/bash')
        env = {**os.environ, 'TERM': 'xterm-256color', 'HOME': home, 'SHELL': shell}
        process = await asyncio.create_subprocess_exec(
            shell, '--login',
            stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
            env=env, cwd=home,
        )
        os.close(slave_fd)
        sess = {'master_fd': master_fd, 'process': process, 'scrollback': b'', 'waiters': []}
        _terminal_sessions[session_id] = sess
        asyncio.create_task(_term_reader(session_id))
    await websocket.send_text(json.dumps({'type': 'session_id', 'session_id': session_id}))
    if sess['scrollback']:
        await websocket.send_bytes(sess['scrollback'])
    master_fd = sess['master_fd']
    waiter = asyncio.Event()
    sess['waiters'].append(waiter)
    async def stream_output():
        sent = len(sess['scrollback'])
        while True:
            waiter.clear()
            chunk = sess['scrollback'][sent:]
            if chunk:
                try: await websocket.send_bytes(chunk)
                except Exception: break
                sent += len(chunk)
            if session_id not in _terminal_sessions:
                break
            try: await asyncio.wait_for(waiter.wait(), timeout=30)
            except asyncio.TimeoutError: pass
    async def write_input():
        while True:
            try:
                msg = await websocket.receive()
                if msg['type'] == 'websocket.disconnect':
                    break
                if msg.get('bytes'):
                    os.write(master_fd, msg['bytes'])
                elif msg.get('text'):
                    try:
                        ev = json.loads(msg['text'])
                        if ev.get('type') == 'resize':
                            cols = max(1, int(ev.get('cols', 80)))
                            rows = max(1, int(ev.get('rows', 24)))
                            fcntl_lib.ioctl(master_fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))
                    except (json.JSONDecodeError, ValueError):
                        os.write(master_fd, msg['text'].encode())
            except (WebSocketDisconnect, Exception):
                break
    out_task = asyncio.create_task(stream_output())
    in_task = asyncio.create_task(write_input())
    try:
        await asyncio.wait([out_task, in_task], return_when=asyncio.FIRST_COMPLETED)
    finally:
        out_task.cancel(); in_task.cancel()
        try: sess['waiters'].remove(waiter)
        except ValueError: pass


if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(level=logging.INFO)
    port = int(os.environ.get("AGENT_PORT", "8001"))
    uvicorn.run("agent:app", host="0.0.0.0", port=port, reload=False)
