"""What every machine offers, the hub's own and each remote agent's alike: its files, git, the
coding tools' stored chats, signing in to those tools, and their models and settings.

main.py (the hub) and agent/agent.py (a remote machine) both mount this router, so a
machine answers the same way wherever it runs. The hub reaches a remote machine's copy through
/api/proxy/<node>/...; the agent puts its token check in front of it.

What differs between the two stays in their own files: running a chat turn (the hub keeps its
events in Redis, the agent in memory), the terminal's entry point, nodes, push and transfers.
"""
import asyncio
import base64
import gzip
import json
import os
import shlex
import time

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from backend import acp, gitops, stats
from backend.config import DEFAULT_WORKDIR
from backend.files import (
    MkdirRequest,
    capabilities as file_capabilities,
    delete_impl,
    file_content_impl,
    inside_home,
    list_dirs_impl,
    list_files_impl,
    mkdir_impl,
    move_impl,
    office_preview_impl,
    raw_file_impl,
    rename_impl,
    search_files_impl,
    stat_impl,
    upload_impl,
)

router = APIRouter()


def _project_dir(path: str) -> str:
    """A folder under home to work in; the default folder for anything else."""
    real = os.path.realpath(path or DEFAULT_WORKDIR)
    return real if inside_home(real) and os.path.isdir(real) else DEFAULT_WORKDIR


@router.get("/api/sessions")
async def list_sessions():
    """Stored sessions of every tool this hub reaches through ACP."""
    try:
        names = [n for n in acp.AGENTS if acp.available(n)]
        per_tool = await asyncio.gather(*(acp.list_sessions(n) for n in names), return_exceptions=True)
        sessions = [s for group in per_tool if isinstance(group, list) for s in group]
        sessions.sort(key=lambda x: x["modified"], reverse=True)
        return {"sessions": sessions}
    except Exception as e:
        return {"sessions": [], "error": str(e)}


_commands_cache: dict = {}


COMMANDS_TTL = 600  # seconds


@router.get("/api/commands")
async def list_commands(workdir: str = DEFAULT_WORKDIR, provider: str = "claude"):
    """Slash commands the tool offers in a folder (cached)."""
    if not acp.available(provider):
        return Response(status_code=400)
    real = _project_dir(workdir)
    key = (provider, real)
    cached = _commands_cache.get(key)
    if cached and time.time() - cached[0] < COMMANDS_TTL:
        return cached[1]
    data = await acp.fetch_commands(provider, real)
    if data is None:
        return {"skills": [], "commands": [], "terminalOnly": []}
    _commands_cache[key] = (time.time(), data)
    return data


@router.get("/api/session/history")
async def session_history(request: Request, session_id: str, source: str = "claude"):
    if not acp.available(source):
        return Response(status_code=400)
    messages = await acp.load_history(source, session_id)
    if messages is None:
        return Response(status_code=404)
    body = json.dumps({"messages": messages}, ensure_ascii=False).encode("utf-8")
    headers = {}
    if len(body) > 4096 and "gzip" in request.headers.get("accept-encoding", ""):
        body = await asyncio.to_thread(gzip.compress, body, 5)   # a long chat is megabytes of text
        headers["Content-Encoding"] = "gzip"
    return Response(content=body, media_type="application/json", headers=headers)


@router.get("/api/session/image")
async def session_image(session_id: str, n: int, source: str = "claude"):
    """One picture from a stored chat's tool results (the history lists them as links)."""
    if not acp.available(source):
        return Response(status_code=400)
    data = await acp.history_image(source, session_id, n)
    if not data:
        return Response(status_code=404)
    try:
        raw = base64.b64decode(data)
    except Exception:
        return Response(status_code=404)
    mime = "image/jpeg" if raw[:3] == b"\xff\xd8\xff" else "image/gif" if raw[:4] == b"GIF8" else "image/webp" if raw[8:12] == b"WEBP" else "image/png"
    return Response(content=raw, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})


class SessionRef(BaseModel):
    source: str = "claude"
    session_id: str
    cwd: str = ""


@router.post("/api/session/delete")
async def session_delete(req: SessionRef):
    if not acp.available(req.source):
        return Response(status_code=400)
    error = await acp.delete_session(req.source, req.session_id)
    return {"ok": not error, "error": error}


@router.post("/api/session/fork")
async def session_fork(req: SessionRef):
    if not acp.available(req.source):
        return Response(status_code=400)
    return await acp.fork_session(req.source, req.session_id, _project_dir(req.cwd))


@router.get("/api/files")
async def list_files(path: str = DEFAULT_WORKDIR):
    return list_files_impl(path)


@router.get("/api/dirs")
async def list_dirs(q: str = ""):
    return list_dirs_impl(q)


@router.post("/api/mkdir")
async def mkdir(req: MkdirRequest):
    result = mkdir_impl(req)
    if result is None:
        return Response(status_code=403)
    return result


@router.get("/api/file/content")
async def file_content(path: str):
    result = file_content_impl(path)
    if result is None:
        return Response(status_code=403)
    return result


@router.get("/api/file/raw")
async def file_raw(path: str, download: bool = False):
    resp = raw_file_impl(path, download)
    if resp is None:
        return Response(status_code=404)
    return resp


@router.get("/api/files/search")
async def files_search(root: str, q: str = ""):
    real = os.path.realpath(root)
    if not inside_home(real) or not os.path.isdir(real):
        return Response(status_code=400)
    return {"files": await asyncio.to_thread(search_files_impl, real, q)}


@router.get("/api/file/stat")
async def file_stat(path: str):
    info = stat_impl(path)
    if info is None:
        return Response(status_code=404)
    return info


@router.put("/api/file/upload")
async def file_upload(request: Request, dir: str, name: str):
    status, payload = await upload_impl(request, dir, name)
    return JSONResponse(payload, status_code=status)


class PathRequest(BaseModel):
    path: str
    name: str = ""
    dst_dir: str = ""


@router.post("/api/file/delete")
async def file_delete(req: PathRequest):
    return await asyncio.to_thread(delete_impl, req.path)


@router.post("/api/file/move")
async def file_move(req: PathRequest):
    return await asyncio.to_thread(move_impl, req.path, req.dst_dir)


@router.post("/api/file/rename")
async def file_rename(req: PathRequest):
    return await asyncio.to_thread(rename_impl, req.path, req.name)


@router.get("/api/models")
async def list_models():
    """Claude's models, for older callers; /api/acp/options?provider= covers every tool."""
    live = await acp.fetch_options("claude") if acp.available("claude") else None
    if not live:
        return JSONResponse({"error": "Not available through ACP"}, status_code=404)
    return acp.models_payload("claude", live)


@router.get("/api/providers")
async def list_providers():
    """Tools this hub can run chats with (all through ACP)."""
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


@router.post("/api/acp/action")
async def acp_action(req: ActionRequest):
    if not acp.available(req.provider):
        return {"error": "not available"}
    fields = {k: v for k, v in req.model_dump().items() if k not in ("provider", "action") and v not in ("", None)}
    return await acp.agent_action(req.provider, req.action, fields)


@router.get("/api/acp/auth/status")
async def acp_auth_status(provider: str = "claude"):
    if not acp.available(provider):
        return {"state": "unavailable"}
    return await acp.auth_status(provider)


class LoginRequest(BaseModel):
    provider: str = ""
    id: str = ""
    text: str = ""


# Signing in from the page: the hub runs the tool's login command and relays its link and code.
@router.post("/api/acp/login/start")
async def acp_login_start(req: LoginRequest):
    return await acp.login_start(req.provider)


@router.post("/api/acp/login/input")
async def acp_login_input(req: LoginRequest):
    return await acp.login_input(req.id, req.text)


@router.get("/api/acp/login/status")
async def acp_login_status(id: str):
    return acp.login_status(id)


@router.post("/api/acp/login/cancel")
async def acp_login_cancel(req: LoginRequest):
    return acp.login_cancel(req.id)


@router.get("/api/acp/options")
async def acp_options(provider: str = "claude"):
    live = await acp.fetch_options(provider) if acp.available(provider) else None
    if not live:
        return JSONResponse({"error": "Not available through ACP"}, status_code=404)
    return acp.models_payload(provider, live)


@router.get("/api/git/status")
async def git_status(path: str):
    return await gitops.status_impl(path)


@router.get("/api/git/diff")
async def git_diff(path: str, file: str):
    return await gitops.diff_impl(path, file)


@router.get("/api/git/branches")
async def git_branches(path: str):
    return await gitops.branches_impl(path)


@router.post("/api/git/commit")
async def git_commit(request: Request):
    b = await request.json()
    return await gitops.commit_impl(str(b.get("path", "")), str(b.get("message", "")), list(b.get("files", [])))


@router.post("/api/git/restore")
async def git_restore(request: Request):
    b = await request.json()
    return await gitops.restore_impl(str(b.get("path", "")), list(b.get("files", [])))


@router.post("/api/git/switch")
async def git_switch(request: Request):
    b = await request.json()
    return await gitops.switch_impl(str(b.get("path", "")), str(b.get("branch", "")), bool(b.get("create")))


@router.get("/api/file/preview")
async def file_preview(path: str):
    """An Office document as a PDF, for the viewer."""
    pdf, error = await office_preview_impl(path)
    if pdf is None:
        return Response(content=json.dumps({"error": error}), status_code=501 if "installed" in (error or "") else 422,
                        media_type="application/json")
    return FileResponse(pdf, media_type="application/pdf", headers={"X-Content-Type-Options": "nosniff"})


@router.get("/api/machine/stats")
async def machine_stats():
    """How busy this machine is: processor, memory, disk and graphics card."""
    try:
        return await stats.collect()
    except (ImportError, OSError, ValueError):       # psutil not installed here yet, or the system hides it
        return JSONResponse({"error": "This machine does not report its load."}, status_code=501)


@router.get("/api/file/capabilities")
async def file_caps():
    return file_capabilities()
