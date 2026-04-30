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

from fastapi import FastAPI, HTTPException, Depends
from fastapi.responses import StreamingResponse, Response
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel
import httpx

AGENT_VERSION = "1.1.0"
CLAUDE_BIN = os.environ.get("CLAUDE_BIN", "/usr/local/bin/claude")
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

AGENT_TOKEN      = os.environ.get("AGENT_TOKEN")      or _identity["token"]
NODE_ID          = os.environ.get("NODE_ID")           or _identity["node_id"]
AGENT_NAME       = os.environ.get("AGENT_NAME")        or socket.gethostname()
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
                else:
                    logging.warning(f"Auto-register attempt {attempt+1} failed: HTTP {resp.status_code} {resp.text[:200]}")
        except Exception as e:
            logging.warning(f"Auto-register attempt {attempt+1} failed: {e!r}")
    logging.error("Auto-registration failed after 5 attempts")


@asynccontextmanager
async def lifespan(app: FastAPI):
    asyncio.create_task(_auto_register())
    asyncio.create_task(_cleanup_old_tasks())
    yield

app = FastAPI(lifespan=lifespan)
security = HTTPBearer()

# ── In-memory task state (no Redis needed) ────────────────────────────────────

class _TaskState:
    def __init__(self):
        self.events: list[str] = []
        self.done: bool = False
        self.queue: asyncio.Queue = asyncio.Queue()
        self.created_at: float = time.monotonic()

_task_states: dict[str, _TaskState] = {}
processes: dict = {}

TASK_TTL = 3600  # clean up after 1h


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


# ── Task execution ──────────────────────────────────────────────────────────

async def run_task(task_id: str, message: str, workdir: str, session_id: str):
    async def push(data: str):
        await task_push(task_id, data)

    cmd = [
        CLAUDE_BIN, "-p", message,
        "--dangerously-skip-permissions",
        "--output-format", "stream-json",
        "--verbose",
    ]
    if session_id:
        cmd.extend(["--resume", session_id])

    try:
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=workdir if os.path.isdir(workdir) else DEFAULT_WORKDIR,
            env={**os.environ},
            limit=4 * 1024 * 1024,
        )
        processes[task_id] = process

        async for raw in process.stdout:
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                await push(line)

        stderr = await process.stderr.read()
        if stderr:
            err = stderr.decode("utf-8", errors="replace").strip()
            await push(json.dumps({"type": "error", "message": err}))

    except Exception as e:
        await push(json.dumps({"type": "error", "message": str(e)}))

    finally:
        processes.pop(task_id, None)
        await push(json.dumps({"type": "done"}))
        await task_set_done(task_id)


# ── Endpoints ───────────────────────────────────────────────────────────────

@app.get("/api/health")
async def health():
    return {"node_id": NODE_ID, "name": AGENT_NAME, "version": AGENT_VERSION, "status": "online"}


class ChatRequest(BaseModel):
    message: str
    workdir: str = DEFAULT_WORKDIR
    session_id: str = ""


@app.post("/api/chat")
async def chat(req: ChatRequest, _auth=Depends(require_auth)):
    task_id = str(uuid.uuid4())
    _get_or_create_task(task_id)
    asyncio.create_task(run_task(task_id, req.message, req.workdir, req.session_id))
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


_CLAUDE_PROJECTS_DIR = os.path.join(os.path.expanduser("~"), ".claude", "projects")


@app.get("/api/sessions")
async def list_sessions(_auth=Depends(require_auth)):
    sessions = []
    try:
        for proj_dir in os.listdir(_CLAUDE_PROJECTS_DIR):
            proj_path = os.path.join(_CLAUDE_PROJECTS_DIR, proj_dir)
            if not os.path.isdir(proj_path):
                continue
            for fname in os.listdir(proj_path):
                if not fname.endswith(".jsonl"):
                    continue
                session_id = fname[:-6]
                fpath = os.path.join(proj_path, fname)
                try:
                    st = os.stat(fpath)
                    cwd = ""
                    last_prompt = ""
                    first_user = ""
                    with open(fpath, "r", errors="replace") as f:
                        for i, line in enumerate(f):
                            if i > 30:
                                break
                            try:
                                d = json.loads(line.strip())
                                if not cwd and "cwd" in d:
                                    cwd = d["cwd"]
                                if not first_user and d.get("type") == "user":
                                    content = d.get("message", {}).get("content", "")
                                    if isinstance(content, str):
                                        first_user = content
                                    elif isinstance(content, list):
                                        for c in content:
                                            if isinstance(c, dict) and c.get("type") == "text":
                                                first_user = c.get("text", "")
                                                break
                            except Exception:
                                pass
                    with open(fpath, "rb") as f:
                        f.seek(max(0, st.st_size - 8192))
                        tail = f.read().decode("utf-8", errors="replace")
                    for line in reversed(tail.splitlines()):
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            d = json.loads(line)
                            if d.get("type") == "last-prompt":
                                last_prompt = d.get("lastPrompt", "")
                                break
                        except Exception:
                            pass
                    display = last_prompt or first_user
                    if display:
                        sessions.append({
                            "session_id": session_id,
                            "cwd": cwd,
                            "last_prompt": display,
                            "modified": int(st.st_mtime),
                        })
                except Exception:
                    continue
        sessions.sort(key=lambda x: x["modified"], reverse=True)
        return {"sessions": sessions}
    except Exception as e:
        return {"sessions": [], "error": str(e)}


@app.get("/api/session/history")
async def session_history(session_id: str, _auth=Depends(require_auth)):
    projects_real = os.path.realpath(_CLAUDE_PROJECTS_DIR)
    for proj_dir in os.listdir(_CLAUDE_PROJECTS_DIR):
        fpath = os.path.join(_CLAUDE_PROJECTS_DIR, proj_dir, session_id + ".jsonl")
        real = os.path.realpath(fpath)
        if not real.startswith(projects_real):
            continue
        if not os.path.exists(real):
            continue
        messages = []
        try:
            with open(real, "r", errors="replace") as f:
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
                        msg = d.get("message", {})
                        content = msg.get("content", "")
                        text = ""
                        if isinstance(content, str):
                            text = content
                        elif isinstance(content, list):
                            parts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
                            text = "\n".join(parts)
                        if text:
                            messages.append({"role": "user", "text": text})
                    elif t == "assistant":
                        msg = d.get("message", {})
                        blocks = []
                        for block in msg.get("content", []):
                            if not isinstance(block, dict):
                                continue
                            if block.get("type") == "text" and block.get("text"):
                                blocks.append({"type": "text", "text": block["text"]})
                            elif block.get("type") == "tool_use":
                                blocks.append({"type": "tool_use", "name": block.get("name", ""), "input": block.get("input", {})})
                        if blocks:
                            messages.append({"role": "assistant", "blocks": blocks})
            return {"messages": messages}
        except Exception as e:
            return {"messages": [], "error": str(e)}
    return Response(status_code=404)


if __name__ == "__main__":
    import uvicorn
    logging.basicConfig(level=logging.INFO)
    port = int(os.environ.get("AGENT_PORT", "8001"))
    uvicorn.run("agent:app", host="0.0.0.0", port=port, reload=False)
