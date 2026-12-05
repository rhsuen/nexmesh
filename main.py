import asyncio
import json
import socket
import uuid
from contextlib import asynccontextmanager
from typing import Optional
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import HTMLResponse, StreamingResponse, Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
import httpx
from backend.config import DEFAULT_WORKDIR, HOST, PORT
from backend.nodes import (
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
    init_db,
    load_imported_sessions as storage_load_imported_sessions,
    node_delete as storage_node_delete,
    node_get as storage_node_get,
    node_save as storage_node_save,
    nodes_get_all as storage_nodes_get_all,
    save_imported_sessions as storage_save_imported_sessions,
    delete_push_subscriptions,
    load_push_subscriptions,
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
    asks_user,
    describe as describe_push,
    describe_ask,
    first_to_ask,
    ensure_vapid_keys,
    first_to_tell,
    get_vapid_public_key,
    load_push_subscriptions_legacy,
    send_push_notification,
)
from backend import acp
from backend import auth
from backend import bundle
from backend import transfer
from backend import machine
from backend.files import raw_file_impl, upload_impl
from backend.terminal import (
    local_terminal_ws,
    proxy_terminal_ws,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    users = await auth.allowed_users()
    print("NexMesh: allowed Tailscale users: " + (", ".join(sorted(users)) or "none (Tailscale is off: only this machine can connect)")
          + (f"; tags: {', '.join(sorted(auth.ALLOWED_TAGS))}" if auth.ALLOWED_TAGS else ""), flush=True)
    await init_db()
    await migrate_redis_metadata_to_db()
    try:
        if await asyncio.to_thread(ensure_vapid_keys):
            await delete_push_subscriptions(await load_push_subscriptions())     # they belong to an older key
    except Exception as e:
        print(f"NexMesh: notifications are off, no push key could be made: {e}", flush=True)
    asyncio.create_task(node_health_loop(storage_nodes_get_all, storage_node_save))
    asyncio.create_task(cleanup_stale_tasks())
    asyncio.create_task(acp.warm_sessions())
    yield
    await close_redis()


app = FastAPI(lifespan=lifespan)
# Only allowed Tailscale users (and this machine itself) get in: see backend/auth.py.
app.add_middleware(auth.TailscaleAuthMiddleware)
# Files, git, stored chats and the tools' sign-in and settings: the same on every machine.
app.include_router(machine.router)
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
    "name": "NexMesh",
    "short_name": "NexMesh",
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
const STATIC_CACHE = 'nexmesh-static';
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
  let data = {title: 'NexMesh', body: 'Task finished'};
  try { data = e.data.json(); } catch {}
  e.waitUntil((async () => {
    // Someone looking at NexMesh right now sees the task end on the page: no notification (and no buzz).
    // The test sent when notifications are turned on is always shown, that is what it is for.
    if (data.tag !== 'test') {
      const open = await clients.matchAll({type: 'window', includeUncontrolled: true});
      if (open.some(c => c.visibilityState === 'visible' && c.focused)) return;
    }
    await self.registration.showNotification(data.title, {
      body: data.body, icon: '/static/icons/icon-192.png', badge: '/static/icons/badge-96.png', tag: data.tag || 'nexmesh', renotify: true
    });
  })());
});
// The browser changes a subscription now and then (it expired, the app was reinstalled, the hub got a new
// key). Without this the notifications would stop without a word: subscribe again with the hub's current
// key and tell the hub, which forgets the old one.
function keyBytes(b64) {
  const raw = atob((b64 + '='.repeat((4 - b64.length % 4) % 4)).replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from(raw, c => c.charCodeAt(0));
}
const post = (url, sub) => fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({subscription: sub.toJSON ? sub.toJSON() : sub})});
self.addEventListener('pushsubscriptionchange', e => {
  e.waitUntil((async () => {
    try {
      const {key} = await (await fetch('/api/push/vapid-public-key')).json();
      if (!key) return;
      const sub = await self.registration.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: keyBytes(key)});
      await post('/api/push/subscribe', sub);
      if (e.oldSubscription && e.oldSubscription.endpoint !== sub.endpoint) await post('/api/push/unsubscribe', e.oldSubscription);
    } catch (err) { /* the page tries again when it is opened */ }
  })());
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
              await self.registration.showNotification('NexMesh task finished', {
                body, icon: '/static/icons/icon-192.png', badge: '/static/icons/badge-96.png', tag: 'task', renotify: true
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
    result = await register_node_impl(req, storage_node_save=storage_node_save)
    if isinstance(result, dict) and result.get("ok"):
        # an agent installed again gets a new id: drop the old entry for the same address
        for node in await storage_nodes_get_all():
            if node.get("url", "").rstrip("/") == result["node"]["url"] and node["id"] != result["node"]["id"]:
                await storage_node_delete(node["id"])
    return result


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


# ── Adding a machine: the installer and the code it installs (backend/bundle.py) ──

@app.get("/install.sh")
async def install_script():
    return Response(content=bundle.installer(), media_type="text/plain; charset=utf-8",
                    headers={"Cache-Control": "no-store"})


@app.get("/install/nexmesh.tar.gz")
async def install_bundle():
    data, version = bundle.bundle()
    return Response(content=data, media_type="application/gzip",
                    headers={"Cache-Control": "no-store", "X-NexMesh-Version": version,
                             "Content-Disposition": 'attachment; filename="nexmesh.tar.gz"'})


# ── Push notifications ────────────────────────────────────────────────────────

@app.get("/api/push/vapid-public-key")
async def vapid_public_key():
    return {"key": get_vapid_public_key()}


@app.post("/api/push/subscribe")
async def push_subscribe(req: PushSubscription):
    await save_push_subscription(req.subscription)
    return {"ok": True}


@app.post("/api/push/unsubscribe")
async def push_unsubscribe(req: PushSubscription):
    await delete_push_subscriptions([req.subscription])
    return {"ok": True}


@app.post("/api/push/test")
async def push_test():
    """A notification to every subscribed device, so turning them on can be seen to work."""
    sent = await send_push_notification("NexMesh", "Notifications are on. You will hear from here when a task finishes.", "test")
    return {"ok": sent > 0, "sent": sent}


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
        await r.set(f"nexus:task:{task_id}:dir", req.workdir or "", ex=TASK_TTL)    # for the notification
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

        project_dir = await r.get(f"nexus:task:{task_id}:dir") or ""

        async def proxy_generate():
            result_text, failure = "", ""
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
                                if ev.get("type") == "error":
                                    failure = str(ev.get("message") or "error")
                                if asks_user(ev) and await first_to_ask(r, task_id, ev["request_id"]):
                                    title, body = describe_ask(project_dir, node.get("name", ""), ev)
                                    asyncio.create_task(send_push_notification(title, body, f"ask-{task_id}"))
                                if ev.get("type") == "done":
                                    if await first_to_tell(r, task_id):
                                        title, body = describe_push(project_dir, node.get("name", ""), result_text, failure)
                                        await send_push_notification(title, body, f"task-{task_id}")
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


# ── Chats imported into the sidebar ───────────────────────────────────────────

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


# ── Files between machines ────────────────────────────────────────────────────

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
