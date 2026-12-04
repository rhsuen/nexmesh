import asyncio
import shlex
import json
import os
import socket
import time
import uuid
from contextlib import asynccontextmanager
from typing import Optional
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse, Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
import httpx
from backend.config import DEFAULT_WORKDIR, HOST, PORT
from backend.nodes import (
    LOCAL_NODE,
    RegisterNodeRequest,
    RotateTokenRequest,
    delete_node_impl,
    list_nodes_impl,
    node_get,
    node_health_loop,
    register_node_impl,
    rotate_node_token_impl,
)
from backend.storage import (
    delete_push_subscriptions,
    init_db,
    load_imported_sessions as storage_load_imported_sessions,
    load_push_subscriptions,
    node_delete as storage_node_delete,
    node_get as storage_node_get,
    node_save as storage_node_save,
    nodes_get_all as storage_nodes_get_all,
    save_imported_sessions as storage_save_imported_sessions,
    save_push_subscription,
    table_count,
)
from backend.tasks import (
    AbortRequest,
    ChatRequest,
    agent_headers,
    route_chat_remote,
    run_task,
)
from backend.redis_client import (
    IMPORTED_SESSIONS_KEY,
    TASK_TTL,
    cleanup_stale_tasks,
    close_redis,
    get_redis,
    get_redis_pubsub,
    task_exists,
    task_get_status,
    task_push,
    task_set_status,
)
from backend.push import (
    get_vapid_public_key,
    load_push_subscriptions_legacy,
    send_push_notification,
)
from backend import acp
from backend import auth
from backend import transfer
from backend import gitops
from backend.files import (
    MkdirRequest,
    delete_impl,
    move_impl,
    rename_impl,
    file_content_impl,
    list_files_impl,
    list_dirs_impl,
    raw_file_impl,
    search_files_impl,
    stat_impl,
    upload_impl,
    office_preview_impl,
    capabilities as file_capabilities,
    inside_home,
    mkdir_impl,
)
from backend.terminal import (
    local_terminal_ws,
    proxy_terminal_ws,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    users = await auth.allowed_users()
    print("Nexus: allowed Tailscale users: " + (", ".join(sorted(users)) or "none (Tailscale is off: only this machine can connect)")
          + (f"; tags: {', '.join(sorted(auth.ALLOWED_TAGS))}" if auth.ALLOWED_TAGS else ""), flush=True)
    await init_db()
    await migrate_redis_metadata_to_db()
    asyncio.create_task(node_health_loop(storage_nodes_get_all, storage_node_save))
    asyncio.create_task(cleanup_stale_tasks())
    asyncio.create_task(acp.warm_sessions())
    yield
    await close_redis()


app = FastAPI(lifespan=lifespan)
# Only allowed Tailscale users (and this machine itself) get in: see backend/auth.py.
app.add_middleware(auth.TailscaleAuthMiddleware)
templates = Jinja2Templates(directory="templates")
class VersionedStatic(StaticFiles):
    """Files linked with ?v=<build> never change under that address: keep them for a year. Others are
    checked every time."""
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            versioned = b"v=" in scope.get("query_string", b"")
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if versioned else "no-cache"
        return response


# Compressed only here: gzip would hold back the chat's event streams.
app.mount("/static", GZipMiddleware(VersionedStatic(directory="static"), minimum_size=1024), name="static")

# In-memory process handles (can't serialize subprocess)
processes = {}  # task_id -> asyncio.subprocess.Process


MANIFEST = {
    "name": "Nexus",
    "short_name": "Nexus",
    "id": "/",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "display_override": ["standalone", "minimal-ui"],
    "background_color": "#18263a",
    "theme_color": "#18263a",
    "icons": [
        {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {"src": "/static/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        {"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"},
    ],
}

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">
  <rect width="192" height="192" rx="32" fill="#18263a"/>
  <g stroke="#ffd0a8" stroke-width="1.5" stroke-linecap="round" opacity="0.5">
    <line x1="96" y1="96" x2="96" y2="44"/>
    <line x1="96" y1="96" x2="141" y2="70"/>
    <line x1="96" y1="96" x2="141" y2="122"/>
    <line x1="96" y1="96" x2="96" y2="148"/>
    <line x1="96" y1="96" x2="51" y2="122"/>
    <line x1="96" y1="96" x2="51" y2="70"/>
    <line x1="96" y1="44" x2="141" y2="70"/>
    <line x1="141" y1="70" x2="141" y2="122"/>
    <line x1="141" y1="122" x2="96" y2="148"/>
    <line x1="96" y1="148" x2="51" y2="122"/>
    <line x1="51" y1="122" x2="51" y2="70"/>
    <line x1="51" y1="70" x2="96" y2="44"/>
  </g>
  <g fill="#fbf8f3">
    <circle cx="96" cy="44" r="4.5"/>
    <circle cx="141" cy="70" r="4.5"/>
    <circle cx="141" cy="122" r="4.5"/>
    <circle cx="96" cy="148" r="4.5"/>
    <circle cx="51" cy="122" r="4.5"/>
    <circle cx="51" cy="70" r="4.5"/>
  </g>
  <circle cx="96" cy="96" r="8" fill="#ffd0a8"/>
</svg>"""

SW_JS = """self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => clients.claim());
const STATIC_CACHE = 'nexus-static';
self.addEventListener('fetch', e => {
  if (e.request.method !== 'GET') return;
  const url = new URL(e.request.url);
  // Files linked as /static/...?v=<build> never change under that address: read them from the cache
  // first, so opening the app does not wait on the network for them.
  if (url.origin === location.origin && url.pathname.startsWith('/static/') && url.searchParams.has('v')) {
    e.respondWith(caches.open(STATIC_CACHE).then(async cache => {
      const hit = await cache.match(e.request);
      if (hit) return hit;
      const res = await fetch(e.request);
      if (res.ok) {
        cache.put(e.request, res.clone());
        cache.keys().then(keys => { if (keys.length > 120) keys.slice(0, keys.length - 120).forEach(k => cache.delete(k)); });
      }
      return res;
    }));
    return;
  }
  e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
});
self.addEventListener('push', e => {
  let data = {title: 'Nexus', body: 'Task finished'};
  try { data = e.data.json(); } catch {}
  e.waitUntil(self.registration.showNotification(data.title, {
    body: data.body, icon: '/icon.svg', badge: '/icon.svg', tag: 'task', renotify: true
  }));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(clients.matchAll({type:'window',includeUncontrolled:true}).then(async list => {
    for (const c of list) {
      c.postMessage({type: 'notificationClicked'});
      if (c.focus) return c.focus();
    }
    if (clients.openWindow) return clients.openWindow('/');
  }));
});
const taskWatchers = new Map();
self.addEventListener('message', e => {
  if (!e.data) return;
  if (e.data.type === 'watchTask') {
    watchTask(e.data.taskId);
  } else if (e.data.type === 'cancelWatchTask') {
    cancelWatchTask(e.data.taskId);
  }
});
function cancelWatchTask(taskId) {
  const ctl = taskWatchers.get(taskId);
  if (ctl) {
    ctl.abort();
    taskWatchers.delete(taskId);
  }
}
async function watchTask(taskId) {
  let resultText = '';
  cancelWatchTask(taskId);
  const ctl = new AbortController();
  taskWatchers.set(taskId, ctl);
  try {
    const res = await fetch('/api/stream/' + taskId, {signal: ctl.signal});
    if (!res.ok) return;
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      buf += dec.decode(value, {stream: true});
      const lines = buf.split('\\n');
      buf = lines.pop();
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        try {
          const ev = JSON.parse(line.slice(6));
          if (ev.type === 'assistant' && ev.message) {
            for (const block of (ev.message.content || [])) {
              if (block.type === 'text') resultText = block.text;
            }
          }
          if (ev.type === 'result') {
            try {
              const cache = await caches.open('task-results-v1');
              await cache.put('/task-result/' + taskId, new Response(
                JSON.stringify({text: resultText, ts: Date.now()}),
                {headers: {'Content-Type': 'application/json'}}
              ));
            } catch(ce) {}
            const list = await clients.matchAll({type:'window', includeUncontrolled:true});
            const visible = list.some(c => c.visibilityState === 'visible');
            if (!visible) {
              const body = (ev.result || 'Task finished').slice(0, 100);
              await self.registration.showNotification('Nexus task finished', {
                body, icon: '/icon.svg', badge: '/icon.svg', tag: 'task', renotify: true
              });
              list.forEach(c => c.postMessage({type:'swNotified', taskId}));
            }
          }
          if (ev.type === 'done' || ev.type === 'error') {
            taskWatchers.delete(taskId);
          }
        } catch {}
      }
    }
  } catch {}
  finally {
    if (taskWatchers.get(taskId) === ctl) taskWatchers.delete(taskId);
  }
}
"""


class ImportedSessionRecord(BaseModel):
    id: str
    claudeSessionId: str
    sessionSource: str = "claude"
    sessionSourceLabel: Optional[str] = None
    provider: str = "claude"
    providerLabel: Optional[str] = None
    title: str = "Imported"
    workdir: str = DEFAULT_WORKDIR
    nodeId: str = "local"
    nodeName: str = "Local"
    createdAt: Optional[str] = None
    updatedAt: Optional[int] = None
    imported: bool = True


class ImportedSessionsPayload(BaseModel):
    sessions: list[ImportedSessionRecord]


class PushSubscription(BaseModel):
    subscription: dict


_migration_done = False


async def migrate_redis_metadata_to_db():
    global _migration_done
    if _migration_done:
        return

    counts = await asyncio.gather(
        table_count("imported_sessions"),
        table_count("nodes"),
        table_count("push_subscriptions"),
    )
    imported_count, nodes_count, push_count = counts

    if imported_count > 0 and nodes_count > 0:
        _migration_done = True
        return

    r = await get_redis()

    if imported_count == 0:
        raw = await r.get(IMPORTED_SESSIONS_KEY)
        if raw:
            try:
                data = json.loads(raw)
            except Exception:
                data = []
            records = []
            if isinstance(data, list):
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    try:
                        rec = ImportedSessionRecord(**item)
                    except Exception:
                        continue
                    if rec.claudeSessionId:
                        records.append(rec.model_dump())
            if records:
                await storage_save_imported_sessions(records)

    if nodes_count == 0:
        raw_nodes = await r.hgetall("nexus:nodes")
        for value in raw_nodes.values():
            try:
                node = json.loads(value)
            except Exception:
                continue
            if not isinstance(node, dict) or not node.get("id"):
                continue
            await storage_node_save(node)

    if push_count == 0:
        for sub in load_push_subscriptions_legacy():
            await save_push_subscription(sub)

    _migration_done = True


# ── Static assets ─────────────────────────────────────────────────────────────

@app.get("/manifest.json")
async def manifest():
    return Response(content=json.dumps(MANIFEST), media_type="application/manifest+json")


@app.get("/sw.js")
async def service_worker():
    return Response(content=SW_JS, media_type="application/javascript",
                    headers={"Service-Worker-Allowed": "/"})


@app.get("/icon.svg")
async def icon():
    return Response(content=ICON_SVG, media_type="image/svg+xml")


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {"default_workdir": DEFAULT_WORKDIR, "hostname": socket.gethostname()})


# ── Nodes ─────────────────────────────────────────────────────────────────────

@app.get("/api/nodes")
async def list_nodes():
    return await list_nodes_impl(storage_nodes_get_all)


@app.post("/api/nodes")
async def register_node(req: RegisterNodeRequest):
    return await register_node_impl(req, storage_node_save=storage_node_save)


@app.delete("/api/nodes/{node_id}")
async def delete_node(node_id: str):
    return await delete_node_impl(node_id, storage_node_delete=storage_node_delete)


@app.post("/api/nodes/{node_id}/rotate-token")
async def rotate_node_token(node_id: str, req: RotateTokenRequest):
    return await rotate_node_token_impl(
        node_id,
        req,
        storage_node_get=storage_node_get,
        storage_node_save=storage_node_save,
    )


# ── Push notifications ────────────────────────────────────────────────────────

@app.get("/api/push/vapid-public-key")
async def vapid_public_key():
    return {"key": get_vapid_public_key()}


@app.post("/api/push/subscribe")
async def push_subscribe(req: PushSubscription):
    await save_push_subscription(req.subscription)
    return {"ok": True}


# ── Chat / task streaming ─────────────────────────────────────────────────────

@app.post("/api/chat")
async def chat(req: ChatRequest):
    r = await get_redis()

    if req.node_id and req.node_id != "local":
        node = await node_get(storage_node_get, req.node_id)
        if not node:
            return Response(
                content=json.dumps({"error": "Node not found"}),
                status_code=404,
                media_type="application/json",
            )
        try:
            result = await route_chat_remote(node, req)
        except Exception as e:
            return Response(
                content=json.dumps({"error": f"Remote agent error: {e}"}),
                status_code=502,
                media_type="application/json",
            )
        task_id = result["task_id"]
        await r.set(f"nexus:task:{task_id}:node", req.node_id, ex=TASK_TTL)
        return {"task_id": task_id, "node_id": req.node_id}

    task_id = req.client_task_id or str(uuid.uuid4())
    await task_set_status(r, task_id, "running")
    asyncio.create_task(run_task(
        task_id,
        req.message,
        req.workdir,
        req.session_id,
        req.provider,
        req.model,
        req.options,
        req.images,
        req.context,
        get_redis=get_redis,
        task_push=task_push,
        task_get_status=task_get_status,
        task_set_status=task_set_status,
        send_push_notification=send_push_notification,
        processes=processes,
        default_workdir=DEFAULT_WORKDIR,
    ))
    return {"task_id": task_id, "node_id": "local"}


@app.get("/api/stream/{task_id}")
async def stream_task(task_id: str):
    r = await get_redis()

    node_id = await r.get(f"nexus:task:{task_id}:node")
    if node_id and node_id != "local":
        node = await node_get(storage_node_get, node_id)
        if not node:
            return Response(status_code=404)

        headers = await agent_headers(node)
        url = node["url"].rstrip("/")
        client = httpx.AsyncClient(timeout=None)
        try:
            req = client.build_request("GET", f"{url}/api/stream/{task_id}", headers=headers)
            resp = await client.send(req, stream=True)
        except Exception:
            await client.aclose()
            return Response(status_code=502)

        if resp.status_code != 200:
            await resp.aclose()
            await client.aclose()
            return Response(status_code=404)

        async def proxy_generate():
            result_text = "Task finished"
            try:
                async for chunk in resp.aiter_text():
                    yield chunk
                    for line in chunk.splitlines():
                        if line.startswith("data: "):
                            try:
                                ev = json.loads(line[6:])
                                if ev.get("type") == "assistant":
                                    for block in (ev.get("message") or {}).get("content", []):
                                        if block.get("type") == "text":
                                            result_text = block["text"][:100]
                                if ev.get("type") == "done":
                                    await send_push_notification("Nexus task finished", result_text)
                            except Exception:
                                pass
            except Exception:
                yield f"data: {json.dumps({'type': 'error', 'message': 'node connection lost'})}\n\n"
                yield f"data: {json.dumps({'type': 'done'})}\n\n"
            finally:
                await resp.aclose()
                await client.aclose()

        return StreamingResponse(
            proxy_generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    if not await task_exists(r, task_id):
        return Response(status_code=404)

    async def generate():
        pubsub_client = await get_redis_pubsub()
        sub = pubsub_client.pubsub()
        await sub.subscribe(f"task:{task_id}")
        idx = 0
        try:
            while True:
                events = await r.lrange(f"task:{task_id}:events", idx, -1)
                for ev in events:
                    yield ev
                    idx += 1

                status = await task_get_status(r, task_id)
                if status == "done":
                    yield f"data: {json.dumps({'type': 'done'})}\n\n"
                    break
                if status == "aborted":
                    yield f"data: {json.dumps({'type': 'aborted'})}\n\n"
                    break

                try:
                    msg = await asyncio.wait_for(
                        sub.get_message(ignore_subscribe_messages=True, timeout=1), timeout=30
                    )
                    _ = msg
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            await sub.unsubscribe(f"task:{task_id}")
            await sub.aclose()

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class PermissionAnswer(BaseModel):
    task_id: str
    request_id: str
    option_id: str = ""


async def _answer_on_node(task_id: str, path: str, body: dict):
    """The question was asked by an agent on another machine: pass the answer there."""
    r = await get_redis()
    node_id = await r.get(f"nexus:task:{task_id}:node")
    if not node_id or node_id == "local":
        return None
    node = await node_get(storage_node_get, node_id)
    if not node:
        return {"ok": False}
    try:
        headers = await agent_headers(node)
        async with httpx.AsyncClient(timeout=10) as client:
            res = await client.post(f"{node['url'].rstrip('/')}{path}", json=body, headers=headers)
        return res.json()
    except Exception:
        return {"ok": False}


@app.post("/api/permission")
async def permission(req: PermissionAnswer):
    remote = await _answer_on_node(req.task_id, "/api/permission", req.model_dump())
    if remote is not None:
        return remote
    return {"ok": acp.answer_permission(req.task_id, req.request_id, req.option_id)}


class FormAnswer(BaseModel):
    task_id: str
    request_id: str
    action: str = "cancel"
    content: dict | None = None


@app.post("/api/elicitation")
async def elicitation(req: FormAnswer):
    remote = await _answer_on_node(req.task_id, "/api/elicitation", req.model_dump())
    if remote is not None:
        return remote
    return {"ok": acp.answer_elicitation(req.task_id, req.request_id, req.action, req.content)}


@app.post("/api/abort")
async def abort(req: AbortRequest):
    r = await get_redis()
    node_id = await r.get(f"nexus:task:{req.proc_id}:node")
    if node_id and node_id != "local":
        node = await node_get(storage_node_get, node_id)
        if node:
            try:
                headers = await agent_headers(node)
                url = node["url"].rstrip("/")
                async with httpx.AsyncClient(timeout=10) as client:
                    await client.post(f"{url}/api/abort", json={"proc_id": req.proc_id}, headers=headers)
            except Exception:
                pass
        return {"ok": True}

    await task_set_status(r, req.proc_id, "aborted")
    proc = processes.pop(req.proc_id, None)
    if not await acp.cancel(req.proc_id) and proc:   # ACP cancel first; kill only as a fallback
        acp.kill_tree(proc)
    await task_push(r, req.proc_id, json.dumps({"type": "aborted"}))
    return {"ok": True}


# ── Proxy ─────────────────────────────────────────────────────────────────────

@app.api_route("/api/proxy/{node_id}/{path:path}", methods=["GET", "POST", "DELETE", "PUT", "PATCH"])
async def proxy(node_id: str, path: str, request: Request):
    node = await node_get(storage_node_get, node_id)
    if not node:
        return Response(status_code=404)

    headers = await agent_headers(node)
    url = node["url"].rstrip("/")
    target = f"{url}/{path}"
    params = dict(request.query_params)

    try:
        body = await request.body()
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.request(
                method=request.method,
                url=target,
                params=params,
                content=body,
                headers={**headers, "content-type": request.headers.get("content-type", "application/json")},
            )
            return Response(
                content=resp.content,
                status_code=resp.status_code,
                media_type=resp.headers.get("content-type", "application/json"),
            )
    except Exception as e:
        return Response(
            content=json.dumps({"error": str(e)}),
            status_code=502,
            media_type="application/json",
        )


# ── Sessions ──────────────────────────────────────────────────────────────────

@app.get("/api/sessions")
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


@app.get("/api/commands")
async def list_commands(workdir: str = DEFAULT_WORKDIR, provider: str = "claude"):
    """Slash commands the tool offers in a folder (cached)."""
    if not acp.available(provider):
        return Response(status_code=400)
    real = os.path.realpath(workdir)
    if not inside_home(real) or not os.path.isdir(real):
        real = DEFAULT_WORKDIR
    key = (provider, real)
    cached = _commands_cache.get(key)
    if cached and time.time() - cached[0] < COMMANDS_TTL:
        return cached[1]
    data = await acp.fetch_commands(provider, real)
    if data is None:
        return {"skills": [], "commands": [], "terminalOnly": []}
    _commands_cache[key] = (time.time(), data)
    return data


@app.get("/api/session/history")
async def session_history(request: Request, session_id: str, source: str = "claude"):
    if not acp.available(source):
        return Response(status_code=400)
    messages = await acp.load_history(source, session_id)
    if messages is None:
        return Response(status_code=404)
    body = json.dumps({"messages": messages}, ensure_ascii=False).encode("utf-8")
    headers = {}
    if len(body) > 4096 and "gzip" in request.headers.get("accept-encoding", ""):
        import gzip
        body = await asyncio.to_thread(gzip.compress, body, 5)   # a long chat is megabytes of text
        headers["Content-Encoding"] = "gzip"
    return Response(content=body, media_type="application/json", headers=headers)


@app.get("/api/session/image")
async def session_image(session_id: str, n: int, source: str = "claude"):
    """One picture from a stored chat's tool results (the history lists them as links)."""
    if not acp.available(source):
        return Response(status_code=400)
    data = await acp.history_image(source, session_id, n)
    if not data:
        return Response(status_code=404)
    import base64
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


@app.post("/api/session/delete")
async def session_delete(req: SessionRef):
    if not acp.available(req.source):
        return Response(status_code=400)
    error = await acp.delete_session(req.source, req.session_id)
    return {"ok": not error, "error": error}


@app.post("/api/session/fork")
async def session_fork(req: SessionRef):
    if not acp.available(req.source):
        return Response(status_code=400)
    real = os.path.realpath(req.cwd or DEFAULT_WORKDIR)
    if not inside_home(real) or not os.path.isdir(real):
        real = DEFAULT_WORKDIR
    return await acp.fork_session(req.source, req.session_id, real)


@app.get("/api/ui/imported-sessions")
async def get_imported_sessions():
    try:
        sessions = []
        for item in await storage_load_imported_sessions():
            try:
                rec = ImportedSessionRecord(**item)
            except Exception:
                continue
            if rec.claudeSessionId:
                sessions.append(rec.model_dump())
        return {"sessions": sessions}
    except Exception as e:
        return {"sessions": [], "error": str(e)}


@app.post("/api/ui/imported-sessions")
async def save_imported_sessions(payload: ImportedSessionsPayload):
    try:
        sessions = []
        for item in payload.sessions[:300]:
            rec = ImportedSessionRecord(**item.model_dump())
            if not rec.claudeSessionId:
                continue
            sessions.append(rec.model_dump())
        await storage_save_imported_sessions(sessions)
        return {"ok": True, "count": len(sessions)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ── File browser ──────────────────────────────────────────────────────────────

@app.get("/api/files")
async def list_files(path: str = DEFAULT_WORKDIR):
    return list_files_impl(path)


@app.get("/api/dirs")
async def list_dirs(q: str = ""):
    return list_dirs_impl(q)


@app.post("/api/mkdir")
async def mkdir(req: MkdirRequest):
    result = mkdir_impl(req)
    if result is None:
        return Response(status_code=403)
    return result


@app.get("/api/file/content")
async def file_content(path: str):
    result = file_content_impl(path)
    if result is None:
        return Response(status_code=403)
    return result


@app.get("/api/file/raw")
async def file_raw(path: str, download: bool = False):
    resp = raw_file_impl(path, download)
    if resp is None:
        return Response(status_code=404)
    return resp


@app.get("/api/files/search")
async def files_search(root: str, q: str = ""):
    real = os.path.realpath(root)
    if not inside_home(real) or not os.path.isdir(real):
        return Response(status_code=400)
    return {"files": await asyncio.to_thread(search_files_impl, real, q)}


@app.get("/api/file/stat")
async def file_stat(path: str):
    info = stat_impl(path)
    if info is None:
        return Response(status_code=404)
    return info


@app.put("/api/file/upload")
async def file_upload(request: Request, dir: str, name: str):
    status, payload = await upload_impl(request, dir, name)
    return JSONResponse(payload, status_code=status)


class PathRequest(BaseModel):
    path: str
    name: str = ""
    dst_dir: str = ""


@app.post("/api/file/delete")
async def file_delete(req: PathRequest):
    return await asyncio.to_thread(delete_impl, req.path)


@app.post("/api/file/move")
async def file_move(req: PathRequest):
    return await asyncio.to_thread(move_impl, req.path, req.dst_dir)


@app.post("/api/file/rename")
async def file_rename(req: PathRequest):
    return await asyncio.to_thread(rename_impl, req.path, req.name)


@app.get("/api/node-file/{node_id}")
async def node_file(node_id: str, path: str, request: Request, download: bool = False):
    """Stream a file from any machine (the local one included) to the browser."""
    if node_id == "local":
        resp = raw_file_impl(path, download)
        return resp if resp is not None else Response(status_code=404)
    node = await node_get(storage_node_get, node_id)
    if not node:
        return Response(status_code=404)
    return await transfer.node_download(node, path, download, request)


@app.put("/api/node-upload/{node_id}")
async def node_upload(node_id: str, request: Request, dir: str, name: str):
    if node_id == "local":
        status, payload = await upload_impl(request, dir, name)
        return JSONResponse(payload, status_code=status)
    node = await node_get(storage_node_get, node_id)
    if not node:
        return Response(status_code=404)
    return await transfer.node_upload(node, dir, name, request)


@app.post("/api/transfer")
async def transfer_start(request: Request):
    result = await transfer.start_job(await request.json(), lambda nid: node_get(storage_node_get, nid))
    return transfer.public(result) if isinstance(result, dict) else result


@app.get("/api/transfers")
async def transfer_list():
    jobs = sorted(transfer.JOBS.values(), key=lambda j: j["started"], reverse=True)
    return {"jobs": [transfer.public(j) for j in jobs]}


@app.post("/api/transfer/{job_id}/cancel")
async def transfer_cancel(job_id: str):
    return {"ok": transfer.cancel_job(job_id)}


@app.get("/api/models")
async def list_models():
    """Claude's models, for older callers; /api/acp/options?provider= covers every tool."""
    live = await acp.fetch_options("claude") if acp.available("claude") else None
    if not live:
        return Response(content=json.dumps({"error": "Not available through ACP"}),
                        status_code=404, media_type="application/json")
    return acp.models_payload("claude", live)


@app.get("/api/providers")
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


@app.post("/api/acp/action")
async def acp_action(req: ActionRequest):
    if not acp.available(req.provider):
        return {"error": "not available"}
    fields = {k: v for k, v in req.model_dump().items() if k not in ("provider", "action") and v not in ("", None)}
    return await acp.agent_action(req.provider, req.action, fields)


@app.get("/api/acp/auth/status")
async def acp_auth_status(provider: str = "claude"):
    if not acp.available(provider):
        return {"state": "unavailable"}
    return await acp.auth_status(provider)


class LoginRequest(BaseModel):
    provider: str = ""
    id: str = ""
    text: str = ""


# Signing in from the page: the hub runs the tool's login command and relays its link and code.
@app.post("/api/acp/login/start")
async def acp_login_start(req: LoginRequest):
    return await acp.login_start(req.provider)


@app.post("/api/acp/login/input")
async def acp_login_input(req: LoginRequest):
    return await acp.login_input(req.id, req.text)


@app.get("/api/acp/login/status")
async def acp_login_status(id: str):
    return acp.login_status(id)


@app.post("/api/acp/login/cancel")
async def acp_login_cancel(req: LoginRequest):
    return acp.login_cancel(req.id)


@app.get("/api/acp/options")
async def acp_options(provider: str = "claude"):
    live = await acp.fetch_options(provider) if acp.available(provider) else None
    if not live:
        return Response(content=json.dumps({"error": "Not available through ACP"}),
                        status_code=404, media_type="application/json")
    return acp.models_payload(provider, live)


@app.get("/api/git/status")
async def git_status(path: str):
    return await gitops.status_impl(path)


@app.get("/api/git/diff")
async def git_diff(path: str, file: str):
    return await gitops.diff_impl(path, file)


@app.get("/api/git/branches")
async def git_branches(path: str):
    return await gitops.branches_impl(path)


@app.post("/api/git/commit")
async def git_commit(request: Request):
    b = await request.json()
    return await gitops.commit_impl(str(b.get("path", "")), str(b.get("message", "")), list(b.get("files", [])))


@app.post("/api/git/restore")
async def git_restore(request: Request):
    b = await request.json()
    return await gitops.restore_impl(str(b.get("path", "")), list(b.get("files", [])))


@app.post("/api/git/switch")
async def git_switch(request: Request):
    b = await request.json()
    return await gitops.switch_impl(str(b.get("path", "")), str(b.get("branch", "")), bool(b.get("create")))


@app.get("/api/file/preview")
async def file_preview(path: str):
    """An Office document as a PDF, for the viewer."""
    pdf, error = await office_preview_impl(path)
    if pdf is None:
        return Response(content=json.dumps({"error": error}), status_code=501 if "installed" in (error or "") else 422,
                        media_type="application/json")
    return FileResponse(pdf, media_type="application/pdf", headers={"X-Content-Type-Options": "nosniff"})


@app.get("/api/file/capabilities")
async def file_caps():
    return file_capabilities()


# ── Terminal ──────────────────────────────────────────────────────────────────

@app.websocket("/ws/terminal")
async def terminal_ws(websocket: WebSocket):
    await websocket.accept()
    params = dict(websocket.query_params)
    node_id = params.get("node_id", "local")
    session_id = params.get("session_id", "")

    if node_id and node_id != "local":
        await proxy_terminal_ws(
            websocket, node_id, session_id,
            lambda nid: node_get(storage_node_get, nid),
            cwd=params.get("cwd", ""),
        )
        return

    await local_terminal_ws(websocket)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=HOST, port=PORT)
