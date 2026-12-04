import asyncio
import shlex
import json
import logging
import os
import secrets
import shutil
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

from fastapi import FastAPI, HTTPException, Depends, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import StreamingResponse, Response, FileResponse, JSONResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel
import httpx

import acp

AGENT_VERSION = "2.0.0"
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


async def run_task(task_id: str, message: str, workdir: str, session_id: str, provider: str,
                   model: str = "", options: Optional[dict] = None, images: Optional[list] = None,
                   context: Optional[dict] = None):
    """Run one chat turn through the tool's ACP adapter and stream it to the hub."""
    cwd = workdir if os.path.isdir(workdir) else DEFAULT_WORKDIR
    chosen = dict(options or {})
    if model:
        chosen["model"] = model

    async def push(data: str):
        await task_push(task_id, data)

    def register(proc):
        processes[task_id] = proc

    try:
        await acp.run_turn(provider, message, cwd, session_id, chosen, task_id, push, register, images, context)
    except Exception as e:
        await push(json.dumps({"type": "error", "message": str(e) or type(e).__name__}))
    finally:
        processes.pop(task_id, None)
        await push(json.dumps({"type": "done"}))
        await task_set_done(task_id)


@app.get("/api/health")
async def health():
    return {"node_id": NODE_ID, "name": AGENT_NAME, "version": AGENT_VERSION, "status": "online", "features": ["transfer", "git", "models", "acp"]}


class ChatRequest(BaseModel):
    message: str
    workdir: str = DEFAULT_WORKDIR
    session_id: str = ""
    provider: str = "claude"
    model: str = ""
    options: dict = {}
    images: list = []
    context: dict = {}


@app.post("/api/chat")
async def chat(req: ChatRequest, _auth=Depends(require_auth)):
    task_id = str(uuid.uuid4())
    _get_or_create_task(task_id)
    asyncio.create_task(run_task(task_id, req.message, req.workdir, req.session_id, req.provider, req.model, req.options, req.images, req.context))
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


class PermissionAnswer(BaseModel):
    task_id: str
    request_id: str
    option_id: str = ""


class FormAnswer(BaseModel):
    task_id: str
    request_id: str
    action: str = "cancel"
    content: dict | None = None


@app.post("/api/permission")
async def permission(req: PermissionAnswer, _auth=Depends(require_auth)):
    return {"ok": acp.answer_permission(req.task_id, req.request_id, req.option_id)}


@app.post("/api/elicitation")
async def elicitation(req: FormAnswer, _auth=Depends(require_auth)):
    return {"ok": acp.answer_elicitation(req.task_id, req.request_id, req.action, req.content)}


@app.post("/api/abort")
async def abort(req: AbortRequest, _auth=Depends(require_auth)):
    proc = processes.pop(req.proc_id, None)
    if not await acp.cancel(req.proc_id) and proc:   # ACP cancel first; kill only as a fallback
        acp.kill_tree(proc)
    await task_set_done(req.proc_id)
    return {"ok": True}


@app.get("/api/files")
async def list_files(path: str = DEFAULT_WORKDIR, _auth=Depends(require_auth)):
    real = os.path.realpath(path)
    home = os.path.expanduser("~")
    if not inside_home(real):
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
                    "link": os.path.islink(full),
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
    if not inside_home(parent):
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



# ── File transfer ─────────────────────────────────────────────────────────────

HOME = os.path.realpath(os.path.expanduser("~"))


def inside_home(path: str) -> bool:
    return path == HOME or path.startswith(HOME + os.sep)

MAX_UPLOAD = int(os.environ.get("NEXUS_MAX_UPLOAD", str(2 * 1024 ** 3)))


def stat_impl(path: str):
    real = os.path.realpath(path)
    if not inside_home(real) or not os.path.isfile(real):
        return None
    st = os.stat(real)
    return {"name": os.path.basename(real), "size": st.st_size, "mtime": st.st_mtime}


def clean_name(name: str) -> str:
    name = os.path.basename((name or "").replace("\\", "/")).strip().strip(".")
    name = "".join(c for c in name if c >= " " and c != "\x7f")
    return name[:200]


# ── Rename and delete ─────────────────────────────────────────────────────────
def _entry_parts(path: str):
    """(parent folder, name) of an entry. The parent is resolved, the last part is not, so a link
    is renamed or removed itself and never what it points to."""
    path = (path or "").rstrip("/")
    parent = os.path.realpath(os.path.dirname(path) or "/")
    name = os.path.basename(path)
    if not name or name in (".", ".."):
        return None, None
    return parent, name


def delete_impl(path: str) -> dict:
    parent, name = _entry_parts(path)
    if not parent or not inside_home(parent):
        return {"ok": False, "error": "Not allowed"}
    full = os.path.join(parent, name)
    if os.path.realpath(full) == HOME.rstrip(os.sep) and not os.path.islink(full):
        return {"ok": False, "error": "The home folder cannot be deleted"}
    try:
        if os.path.islink(full) or not os.path.isdir(full):
            os.remove(full)
        else:
            shutil.rmtree(full)   # links inside are removed themselves, never followed
        return {"ok": True}
    except FileNotFoundError:
        return {"ok": False, "error": "Not found"}
    except OSError as e:
        return {"ok": False, "error": e.strerror or str(e)}


def rename_impl(path: str, new_name: str) -> dict:
    parent, name = _entry_parts(path)
    new_name = clean_name(new_name)
    if not parent or not inside_home(parent):
        return {"ok": False, "error": "Not allowed"}
    if not new_name:
        return {"ok": False, "error": "Name cannot be empty"}
    source, target = os.path.join(parent, name), os.path.join(parent, new_name)
    if not os.path.lexists(source):
        return {"ok": False, "error": "Not found"}
    if os.path.lexists(target):
        return {"ok": False, "error": f"“{new_name}” already exists here"}
    try:
        os.rename(source, target)
        return {"ok": True, "path": target, "name": new_name}
    except OSError as e:
        return {"ok": False, "error": e.strerror or str(e)}


def move_impl(path: str, dst_dir: str) -> dict:
    """Move an entry into another folder on this machine (no copy, so it is instant)."""
    parent, name = _entry_parts(path)
    dest = os.path.realpath(dst_dir or "")
    if not parent or not inside_home(parent) or not inside_home(dest) or not os.path.isdir(dest):
        return {"ok": False, "error": "Destination folder not found"}
    source = os.path.join(parent, name)
    if not os.path.lexists(source):
        return {"ok": False, "error": "Not found"}
    if os.path.isdir(source) and not os.path.islink(source):
        real = os.path.realpath(source)
        if dest == real or dest.startswith(real + os.sep):
            return {"ok": False, "error": "A folder cannot be moved into itself"}
    if dest == parent:
        return {"ok": False, "error": "It is already in that folder"}
    stem, ext = os.path.splitext(name)
    target = os.path.join(dest, name)
    for i in range(1, 1000):
        if not os.path.lexists(target):
            break
        target = os.path.join(dest, f"{stem} ({i}){ext}")
    try:
        shutil.move(source, target)   # a rename on one disk, copy and remove across disks
        return {"ok": True, "path": target, "name": os.path.basename(target)}
    except OSError as e:
        return {"ok": False, "error": e.strerror or str(e)}


def claim_file(directory: str, name: str):
    """Create an empty file that does not exist yet (name, name (1).ext, ...) and
    return (path, fd). O_EXCL makes two uploads of the same name safe."""
    stem, ext = os.path.splitext(name)
    for i in range(0, 1000):
        candidate = name if i == 0 else f"{stem} ({i}){ext}"
        full = os.path.join(directory, candidate)
        try:
            fd = os.open(full, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
            return full, fd
        except FileExistsError:
            continue
    raise FileExistsError(name)


async def upload_impl(request, directory: str, name: str):
    """Stream the request body into a new file in `directory`.
    Returns (status, payload)."""
    real_dir = os.path.realpath(directory)
    if not inside_home(real_dir) or not os.path.isdir(real_dir):
        return 404, {"error": "Folder not found"}
    name = clean_name(name)
    if not name:
        return 400, {"error": "Missing file name"}
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_UPLOAD:
        return 413, {"error": f"File is larger than the {MAX_UPLOAD // 1024 ** 2} MB limit"}
    try:
        full, fd = claim_file(real_dir, name)
    except OSError as e:
        return 403, {"error": f"Cannot write here: {e.strerror or e}"}
    written = 0
    ok = False
    try:
        with os.fdopen(fd, "wb") as out:
            async for chunk in request.stream():
                written += len(chunk)
                if written > MAX_UPLOAD:
                    return 413, {"error": f"File is larger than the {MAX_UPLOAD // 1024 ** 2} MB limit"}
                out.write(chunk)
        ok = True
        return 200, {"path": full, "name": os.path.basename(full), "size": written}
    except OSError as e:
        return 507, {"error": f"Write failed: {e.strerror or e}"}
    finally:
        if not ok:
            try:
                os.remove(full)
            except OSError:
                pass


@app.get("/api/file/stat")
async def file_stat(path: str, _auth=Depends(require_auth)):
    info = stat_impl(path)
    if info is None:
        return Response(status_code=404)
    return info


@app.get("/api/file/raw")
async def file_raw(path: str, download: bool = False, _auth=Depends(require_auth)):
    from urllib.parse import quote
    real = os.path.realpath(path)
    if not inside_home(real) or not os.path.isfile(real):
        return Response(status_code=404)
    disp = "attachment" if download else "inline"
    import mimetypes
    media = mimetypes.guess_type(real)[0] or "application/octet-stream"
    if os.path.splitext(real)[1].lower() in (".html", ".htm", ".xhtml", ".svg", ".js", ".mjs", ".css", ".xml"):
        media = "text/plain; charset=utf-8"
    return FileResponse(real, media_type=media, headers={
        "Content-Disposition": f"{disp}; filename*=UTF-8''{quote(os.path.basename(real), safe='')}",
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})


class PathRequest(BaseModel):
    path: str
    name: str = ""
    dst_dir: str = ""


@app.post("/api/file/delete")
async def file_delete(req: PathRequest, _auth=Depends(require_auth)):
    return await asyncio.to_thread(delete_impl, req.path)


@app.post("/api/file/move")
async def file_move(req: PathRequest, _auth=Depends(require_auth)):
    return await asyncio.to_thread(move_impl, req.path, req.dst_dir)


@app.post("/api/file/rename")
async def file_rename(req: PathRequest, _auth=Depends(require_auth)):
    return await asyncio.to_thread(rename_impl, req.path, req.name)


@app.put("/api/file/upload")
async def file_upload(request: Request, dir: str, name: str, _auth=Depends(require_auth)):
    status, payload = await upload_impl(request, dir, name)
    return JSONResponse(payload, status_code=status)



# ── File search for @mentions ─────────────────────────────────────────────────
# (same code as the hub's backend/files.py)
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".cache", ".next", "target"}


def search_files_impl(root: str, query: str, limit: int = 30) -> list:
    """Files under root whose relative path contains the query (case-insensitive), best matches first."""
    q = (query or "").lower()
    hits, scanned = [], 0
    root = os.path.realpath(root)
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
        depth = base[len(root):].count(os.sep)
        if depth >= 8:
            dirs[:] = []
        for name in files:
            scanned += 1
            if scanned > 20000:
                break
            rel = os.path.relpath(os.path.join(base, name), root)
            low = rel.lower()
            if q in low:
                # file name match first, then shorter paths
                hits.append((0 if q in name.lower() else 1, len(rel), rel))
        if scanned > 20000:
            break
    hits.sort()
    return [h[2] for h in hits[:limit]]


@app.get("/api/files/search")
async def files_search(root: str, q: str = "", _auth=Depends(require_auth)):
    real = os.path.realpath(root)
    if not inside_home(real) or not os.path.isdir(real):
        return Response(status_code=400)
    return {"files": await asyncio.to_thread(search_files_impl, real, q)}


# ── ACP: tools, their settings, stored sessions ───────────────────────────────

@app.get("/api/providers")
async def list_providers(_auth=Depends(require_auth)):
    return [{"id": a.name, "name": a.label, "desc": a.desc, "acp": True,
             "login": " ".join(shlex.quote(x) for x in a.login), "webLogin": a.web_login}
            for a in acp.AGENTS.values() if a.available()]


class ActionRequest(BaseModel):
    provider: str = "claude"
    action: str
    sessionId: str = ""
    title: str = ""
    cwd: str = ""
    methodId: str = ""
    providerId: str = ""
    apiType: str = ""
    baseUrl: str = ""
    headers: dict | None = None


@app.post("/api/acp/action")
async def acp_action(req: ActionRequest, _auth=Depends(require_auth)):
    if not acp.available(req.provider):
        return {"error": "not available"}
    fields = {k: v for k, v in req.model_dump().items() if k not in ("provider", "action") and v not in ("", None)}
    return await acp.agent_action(req.provider, req.action, fields)


@app.get("/api/acp/auth/status")
async def acp_auth_status(provider: str = "claude", _auth=Depends(require_auth)):
    if not acp.available(provider):
        return {"state": "unavailable"}
    return await acp.auth_status(provider)


class LoginRequest(BaseModel):
    provider: str = ""
    id: str = ""
    text: str = ""


# Signing in from the page: the agent runs the tool's login command and relays its link and code.
@app.post("/api/acp/login/start")
async def acp_login_start(req: LoginRequest, _auth=Depends(require_auth)):
    return await acp.login_start(req.provider)


@app.post("/api/acp/login/input")
async def acp_login_input(req: LoginRequest, _auth=Depends(require_auth)):
    return await acp.login_input(req.id, req.text)


@app.get("/api/acp/login/status")
async def acp_login_status(id: str, _auth=Depends(require_auth)):
    return acp.login_status(id)


@app.post("/api/acp/login/cancel")
async def acp_login_cancel(req: LoginRequest, _auth=Depends(require_auth)):
    return acp.login_cancel(req.id)


@app.get("/api/acp/options")
async def acp_options(provider: str = "claude", _auth=Depends(require_auth)):
    live = await acp.fetch_options(provider) if acp.available(provider) else None
    if not live:
        return JSONResponse({"error": "Not available through ACP"}, status_code=404)
    return acp.models_payload(provider, live)


@app.get("/api/commands")
async def list_commands(workdir: str = DEFAULT_WORKDIR, provider: str = "claude", _auth=Depends(require_auth)):
    real = os.path.realpath(workdir)
    if not inside_home(real) or not os.path.isdir(real) or not acp.available(provider):
        return {"skills": [], "commands": [], "terminalOnly": []}
    return await acp.fetch_commands(provider, real) or {"skills": [], "commands": [], "terminalOnly": []}


# ── Git: the changes panel (same code as the hub's backend/gitops.py) ─────────
DIFF_LIMIT = 400_000


async def _git(cwd: str, *args: str, timeout: int = 25):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C.UTF-8", "GIT_OPTIONAL_LOCKS": "0"}
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", "-c", "core.quotepath=false", "-c", "color.ui=false", *args,
            cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
            stdin=asyncio.subprocess.DEVNULL)
    except FileNotFoundError:
        return 127, "", "git is not installed on this machine"
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, "", "git took too long"
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace").strip()


async def _root(path: str):
    """(root, error). `path` may be a folder or a file inside a repository."""
    real = os.path.realpath(path)
    if not _inside_home(real):
        return None, "Not allowed"
    folder = real if os.path.isdir(real) else os.path.dirname(real)
    if not os.path.isdir(folder):
        return None, "Folder not found"
    rc, out, err = await _git(folder, "rev-parse", "--show-toplevel")
    if rc != 0:
        return None, None            # not a repository
    root = os.path.realpath(out.strip())
    if not _inside_home(root):
        return None, "Not allowed"
    return root, None


def _inside_home(p: str) -> bool:
    home = os.path.realpath(os.path.expanduser("~"))
    return p == home or p.startswith(home + os.sep)


def _rel_ok(root: str, rel: str):
    """A path relative to the repository, with no way out of it."""
    if not rel or os.path.isabs(rel) or "\0" in rel:
        return None
    full = os.path.realpath(os.path.join(root, rel))
    if full != root and not full.startswith(root + os.sep):
        return None
    return os.path.normpath(rel)


def _parse_status(raw: str):
    parts = raw.split("\0")
    branch, upstream, ahead, behind, files = "", "", 0, 0, []
    i = 0
    while i < len(parts):
        rec = parts[i]
        i += 1
        if not rec:
            continue
        if rec.startswith("## "):
            head = rec[3:]
            if head.startswith("No commits yet on "):
                branch = head[len("No commits yet on "):]
            elif head.startswith("HEAD (no branch)"):
                branch = "(detached)"
            else:
                name, _, rest = head.partition("...")
                branch = name
                if rest:
                    upstream, _, track = rest.partition(" [")
                    for bit in track.rstrip("]").split(", "):
                        if bit.startswith("ahead "):
                            ahead = int(bit[6:])
                        elif bit.startswith("behind "):
                            behind = int(bit[7:])
            continue
        x, y, path = rec[0], rec[1], rec[3:]
        old = None
        if x in "RC":
            old = parts[i] if i < len(parts) else None
            i += 1
        code = "?" if x == "?" else ("U" if "U" in (x, y) or (x, y) in (("A", "A"), ("D", "D")) else
                                     (x if x not in " " else y))
        files.append({"path": path, "old": old, "status": code, "staged": x not in " ?", "add": 0, "del": 0})
    return branch, upstream, ahead, behind, files


async def status_impl(path: str) -> dict:
    root, err = await _root(path)
    if err:
        return {"error": err}
    if root is None:
        return {"repo": False}
    rc, out, serr = await _git(root, "status", "--porcelain=v1", "-b", "-z", "--untracked-files=all")
    if rc != 0:
        return {"repo": True, "root": root, "error": serr or "git status failed"}
    branch, upstream, ahead, behind, files = _parse_status(out)
    rc, num, _ = await _git(root, "diff", "HEAD", "--numstat", "-z")
    if rc == 0:
        counts = {}
        recs = num.split("\0")
        k = 0
        while k < len(recs):
            r = recs[k]
            k += 1
            if not r:
                continue
            a, d, p = r.split("\t", 2)
            if p == "":                      # rename: the next two records are old and new
                k += 2
                p = recs[k - 1]
            counts[p] = (a, d)
        for f in files:
            a, d = counts.get(f["path"], ("0", "0"))
            f["add"] = int(a) if a.isdigit() else None    # None: binary
            f["del"] = int(d) if d.isdigit() else None
    for f in files:
        if f["status"] == "?":                    # new file: every line counts as added
            full = os.path.join(root, f["path"])
            try:
                if os.path.getsize(full) > 1_000_000:
                    f["add"] = None
                    continue
                with open(full, "rb") as fh:
                    data = fh.read()
                f["add"] = None if b"\0" in data[:8192] else data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)
            except OSError:
                f["add"] = 0
    return {"repo": True, "root": root, "branch": branch, "upstream": upstream,
            "ahead": ahead, "behind": behind, "files": files, "clean": not files}


async def diff_impl(path: str, rel: str) -> dict:
    root, err = await _root(path)
    if err or root is None:
        return {"error": err or "Not a git repository"}
    rel = _rel_ok(root, rel)
    if rel is None:
        return {"error": "Bad file path"}
    rc, _, _ = await _git(root, "ls-files", "--error-unmatch", "--", rel)
    tracked = rc == 0
    if tracked:
        rc, out, serr = await _git(root, "diff", "HEAD", "--no-ext-diff", "-U4", "--", rel)
        if rc != 0:                                   # no commits yet
            rc, out, serr = await _git(root, "diff", "--cached", "--no-ext-diff", "-U4", "--", rel)
    else:
        rc, out, serr = await _git(root, "diff", "--no-index", "--no-ext-diff", "-U4", "--", os.devnull, rel)
        if rc == 1:
            rc = 0
    if rc != 0:
        return {"error": serr or "Could not read the diff"}
    truncated = len(out) > DIFF_LIMIT
    return {"path": rel, "diff": out[:DIFF_LIMIT], "truncated": truncated, "untracked": not tracked}


async def commit_impl(path: str, message: str, files: list) -> dict:
    root, err = await _root(path)
    if err or root is None:
        return {"error": err or "Not a git repository"}
    message = (message or "").strip()
    if not message:
        return {"error": "Write a commit message first"}
    rels = []
    for f in files or []:
        r = _rel_ok(root, f)
        if r is None:
            return {"error": "Bad file path"}
        rels.append(r)
    if not rels:
        return {"error": "Pick at least one file"}
    # Stage what exists (or is still in the index). A path that is already fully gone,
    # such as the old name of a staged rename, has nothing to add; --only below handles it.
    addable = []
    for rel in rels:
        rc, _, _ = await _git(root, "ls-files", "--error-unmatch", "--", rel)
        if rc == 0 or os.path.lexists(os.path.join(root, rel)):
            addable.append(rel)
    if addable:
        rc, _, serr = await _git(root, "add", "-A", "--", *addable)
        if rc != 0:
            return {"error": serr or "git add failed"}
    rc, out, serr = await _git(root, "commit", "-m", message, "--only", "--", *rels, timeout=120)
    if rc != 0:
        return {"error": (serr or out).strip() or "Commit failed"}
    rc, short, _ = await _git(root, "rev-parse", "--short", "HEAD")
    return {"ok": True, "commit": short.strip()}


async def restore_impl(path: str, files: list) -> dict:
    """Throw away changes to the listed files; untracked files are deleted."""
    root, err = await _root(path)
    if err or root is None:
        return {"error": err or "Not a git repository"}
    if not files:
        return {"error": "Pick at least one file"}
    rels = []
    for f in files:
        r = _rel_ok(root, f)
        if r is None:
            return {"error": "Bad file path"}
        rels.append(r)
    for rel in rels:
        rc, _, _ = await _git(root, "ls-files", "--error-unmatch", "--", rel)
        if rc != 0:
            full = os.path.join(root, rel)
            if os.path.isfile(full) and not os.path.islink(full):
                os.remove(full)
            continue
        rc, _, serr = await _git(root, "restore", "--source=HEAD", "--staged", "--worktree", "--", rel)
        if rc != 0:
            return {"error": serr or f"Could not restore {rel}"}
    return {"ok": True}


async def branches_impl(path: str) -> dict:
    root, err = await _root(path)
    if err or root is None:
        return {"error": err or "Not a git repository"}
    rc, out, serr = await _git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    if rc != 0:
        return {"error": serr}
    return {"branches": [b for b in out.splitlines() if b]}


async def switch_impl(path: str, branch: str, create: bool) -> dict:
    root, err = await _root(path)
    if err or root is None:
        return {"error": err or "Not a git repository"}
    branch = (branch or "").strip()
    rc, _, _ = await _git(root, "check-ref-format", "--branch", branch)
    if not branch or branch.startswith("-") or rc != 0:
        return {"error": "That is not a valid branch name"}
    args = ["switch", "-c", branch] if create else ["switch", branch]
    rc, out, serr = await _git(root, *args)
    if rc != 0:
        return {"error": serr or "Could not switch branch"}
    return {"ok": True}


@app.get("/api/git/status")
async def git_status(path: str, _auth=Depends(require_auth)):
    return await status_impl(path)


@app.get("/api/git/diff")
async def git_diff(path: str, file: str, _auth=Depends(require_auth)):
    return await diff_impl(path, file)


@app.get("/api/git/branches")
async def git_branches(path: str, _auth=Depends(require_auth)):
    return await branches_impl(path)


@app.post("/api/git/commit")
async def git_commit(request: Request, _auth=Depends(require_auth)):
    b = await request.json()
    return await commit_impl(str(b.get("path", "")), str(b.get("message", "")), list(b.get("files", [])))


@app.post("/api/git/restore")
async def git_restore(request: Request, _auth=Depends(require_auth)):
    b = await request.json()
    return await restore_impl(str(b.get("path", "")), list(b.get("files", [])))


@app.post("/api/git/switch")
async def git_switch(request: Request, _auth=Depends(require_auth)):
    b = await request.json()
    return await switch_impl(str(b.get("path", "")), str(b.get("branch", "")), bool(b.get("create")))


@app.get("/api/sessions")
async def list_sessions(_auth=Depends(require_auth)):
    names = [n for n in acp.AGENTS if acp.available(n)]
    per_tool = await asyncio.gather(*(acp.list_sessions(n) for n in names), return_exceptions=True)
    sessions = [s for group in per_tool if isinstance(group, list) for s in group]
    sessions.sort(key=lambda x: x["modified"], reverse=True)
    return {"sessions": sessions}


@app.get("/api/session/history")
async def session_history(session_id: str, source: str = "claude", _auth=Depends(require_auth)):
    if not acp.available(source):
        return Response(status_code=400)
    messages = await acp.load_history(source, session_id)
    if messages is None:
        return Response(status_code=404)
    return {"messages": messages}


class SessionRef(BaseModel):
    source: str = "claude"
    session_id: str
    cwd: str = ""


@app.post("/api/session/delete")
async def session_delete(req: SessionRef, _auth=Depends(require_auth)):
    if not acp.available(req.source):
        return Response(status_code=400)
    error = await acp.delete_session(req.source, req.session_id)
    return {"ok": not error, "error": error}


@app.post("/api/session/fork")
async def session_fork(req: SessionRef, _auth=Depends(require_auth)):
    if not acp.available(req.source):
        return Response(status_code=400)
    real = os.path.realpath(req.cwd or DEFAULT_WORKDIR)
    if not inside_home(real) or not os.path.isdir(real):
        real = DEFAULT_WORKDIR
    return await acp.fork_session(req.source, req.session_id, real)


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

def _resolve_dir(raw: str):
    """The folder asked for, if it exists here; otherwise None."""
    if not raw:
        return None
    path = os.path.realpath(os.path.expanduser(raw))
    return path if os.path.isdir(path) else None


def _cd_if_idle(sess: dict, path: str) -> str:
    """Move the shell to path, but only while it sits at its prompt.

    When a program runs in the foreground (vim, a build, ssh) the typed line would go to that
    program, so nothing is sent. Ctrl-E Ctrl-U first clears a half-typed line (readline keeps it,
    Ctrl-Y brings it back), and the leading space keeps the cd out of the shell's history.
    Returns "moved", "here" (already there), "busy" (nothing sent) or "" (no folder).
    """
    if not path:
        return ""
    process = sess.get("process")
    try:
        if not process or os.tcgetpgrp(sess["master_fd"]) != process.pid:
            return "busy"
    except OSError:
        return "busy"
    try:  # already there: leave it alone (no /proc on macOS, so then just cd)
        if os.path.realpath(os.readlink(f"/proc/{process.pid}/cwd")) == path:
            return "here"
    except OSError:
        pass
    os.write(sess["master_fd"], f"\x05\x15 cd -- {shlex.quote(path)}\n".encode())
    return "moved"


@app.websocket("/ws/terminal")
async def terminal_ws(websocket: WebSocket):
    await websocket.accept()
    loop = asyncio.get_running_loop()
    params = dict(websocket.query_params)
    session_id = params.get('session_id', '')
    # the folder of the chat the terminal was opened from
    start_dir = _resolve_dir(params.get('cwd', ''))
    sess = _terminal_sessions.get(session_id) if session_id else None
    cd_result = _cd_if_idle(sess, start_dir) if sess else ''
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
            start_new_session=True,  # own session, with the pty as its controlling terminal
            preexec_fn=lambda: fcntl_lib.ioctl(0, termios.TIOCSCTTY, 0),
            env=env, cwd=start_dir or home,
        )
        os.close(slave_fd)
        sess = {'master_fd': master_fd, 'process': process, 'scrollback': b'', 'waiters': []}
        _terminal_sessions[session_id] = sess
        asyncio.create_task(_term_reader(session_id))
    await websocket.send_text(json.dumps({'type': 'session_id', 'session_id': session_id}))
    if cd_result == 'busy':  # the page keeps the folder and asks again next time
        await websocket.send_text(json.dumps({'type': 'cd_skipped', 'cwd': start_dir}))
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
                        if ev.get('type') == 'cd':
                            target = _resolve_dir(str(ev.get('cwd') or ''))
                            if _cd_if_idle(sess, target) == 'busy':
                                await websocket.send_text(json.dumps({'type': 'cd_skipped', 'cwd': target}))
                        elif ev.get('type') == 'resize':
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
    uvicorn.run(app, host="0.0.0.0", port=port, reload=False)
