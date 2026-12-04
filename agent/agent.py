"""NexMesh agent: lets a hub use this machine.

It answers the same machine API as the hub itself (backend/machine.py: files, git, stored chats,
signing in to the coding tools) and runs chat turns and terminals here. Every request needs the
agent's token, which the hub sends; the agent registers itself with the hub on start.

It runs from a checkout of the whole repository, since it uses the hub's backend/ package.

Settings (environment):
    HUB_URL            the hub to register with, e.g. http://hub.tailnet.ts.net:8089
    AGENT_PUBLIC_URL   where the hub reaches this agent, e.g. http://this-node.tailnet.ts.net:8001
    AGENT_NAME         name shown in the hub (default: host name)
    AGENT_PORT         port to listen on (default: 8001)
    AGENT_TOKEN        token the hub must send (default: made up once and kept)
    AGENT_DATA_DIR     the agent's own files (default: ~/.config/nexmesh-agent)
    DEFAULT_WORKDIR, CLAUDE_BIN, CODEX_BIN, OPENCODE_BIN, GEMINI_BIN, AGY_BIN
                       the same as the hub's NEXMESH_* settings (backend/config.py)
"""
import os
import sys

# The agent's own setting names, kept for existing installs, are the hub's NEXMESH_* ones here.
# This has to happen before backend.config is imported, since it reads them once.
_SETTINGS = {
    "AGENT_DATA_DIR": "NEXMESH_DATA_DIR",
    "DEFAULT_WORKDIR": "NEXMESH_WORKDIR",
    "CLAUDE_BIN": "NEXMESH_CLAUDE_BIN",
    "CODEX_BIN": "NEXMESH_CODEX_BIN",
    "OPENCODE_BIN": "NEXMESH_OPENCODE_BIN",
    "GEMINI_BIN": "NEXMESH_GEMINI_BIN",
    "AGY_BIN": "NEXMESH_AGY_BIN",
}
for _old, _new in _SETTINGS.items():
    if os.environ.get(_old):
        os.environ[_new] = os.environ[_old]
os.environ.setdefault("NEXMESH_DATA_DIR", os.path.join(os.path.expanduser("~"), ".config", "nexmesh-agent"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import asyncio  # noqa: E402
import hmac  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import secrets  # noqa: E402
import socket  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from contextlib import asynccontextmanager  # noqa: E402
from typing import Optional  # noqa: E402

import httpx  # noqa: E402
from fastapi import Depends, FastAPI, HTTPException, WebSocket  # noqa: E402
from fastapi.responses import Response, StreamingResponse  # noqa: E402
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from backend import acp, machine  # noqa: E402
from backend.config import DATA_DIR, DEFAULT_WORKDIR  # noqa: E402
from backend.terminal import local_terminal_ws  # noqa: E402

AGENT_VERSION = "2.1.0"
HUB_URL = os.environ.get("HUB_URL", "").rstrip("/")


# ── Identity ─────────────────────────────────────────────────────────────────

_CONFIG_FILE = os.path.join(DATA_DIR, "agent_config.json")


def _load_or_create_identity() -> dict:
    if os.path.exists(_CONFIG_FILE):
        try:
            with open(_CONFIG_FILE) as f:
                return json.load(f)
        except (OSError, ValueError):
            pass
    config = {"token": secrets.token_hex(32), "node_id": str(uuid.uuid4())}
    try:
        fd = os.open(_CONFIG_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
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


# ── The token every request needs ────────────────────────────────────────────

security = HTTPBearer()


def _token_ok(token: str) -> bool:
    return bool(AGENT_TOKEN) and hmac.compare_digest(token.encode(), AGENT_TOKEN.encode())


def require_auth(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if not _token_ok(credentials.credentials):
        raise HTTPException(status_code=401, detail="Invalid token")
    return credentials


# ── Chat turns: events kept in memory until the hub has read them ────────────

class _TaskState:
    def __init__(self):
        self.events: list[str] = []
        self.done: bool = False
        self.queue: asyncio.Queue = asyncio.Queue()
        self.created_at: float = time.monotonic()


_task_states: dict[str, _TaskState] = {}
processes: dict[str, asyncio.subprocess.Process] = {}
TASK_TTL = 3600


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
        for tid in [tid for tid, s in _task_states.items() if s.done and s.created_at < cutoff]:
            _task_states.pop(tid, None)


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


# ── App ──────────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    asyncio.create_task(_auto_register())
    asyncio.create_task(_cleanup_old_tasks())
    yield


app = FastAPI(lifespan=lifespan)
# Files, git, stored chats and the tools' sign-in and settings: the same as on the hub.
app.include_router(machine.router, dependencies=[Depends(require_auth)])


@app.get("/api/health")
async def health():
    return {"node_id": NODE_ID, "name": AGENT_NAME, "version": AGENT_VERSION, "status": "online",
            "features": ["transfer", "git", "models", "acp"]}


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
    _task_states[task_id] = _TaskState()
    asyncio.create_task(run_task(task_id, req.message, req.workdir, req.session_id, req.provider,
                                 req.model, req.options, req.images, req.context))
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

    return StreamingResponse(generate(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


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


@app.websocket("/ws/terminal")
async def terminal_ws(websocket: WebSocket):
    # a shell on this machine: only for the hub, which sends the token
    bearer = websocket.headers.get("authorization", "")
    if not bearer.startswith("Bearer ") or not _token_ok(bearer[7:].strip()):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    await local_terminal_ws(websocket)


if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(level=logging.INFO)
    uvicorn.run(app, host=os.environ.get("AGENT_HOST", "0.0.0.0"), port=int(os.environ.get("AGENT_PORT", "8001")))
