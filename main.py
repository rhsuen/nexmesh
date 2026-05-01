import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from typing import Optional
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import HTMLResponse, StreamingResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
import httpx
from backend.sessions import (
    find_claude_session_file,
    find_codex_session_file,
    list_claude_sessions,
    list_codex_sessions,
    load_claude_history,
    load_codex_history,
)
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
from backend.files import (
    MkdirRequest,
    file_content_impl,
    list_files_impl,
    mkdir_impl,
)
from backend.terminal import (
    local_terminal_ws,
    proxy_terminal_ws,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await migrate_redis_metadata_to_db()
    asyncio.create_task(node_health_loop(storage_nodes_get_all, storage_node_save))
    asyncio.create_task(cleanup_stale_tasks())
    yield
    await close_redis()


app = FastAPI(lifespan=lifespan)
templates = Jinja2Templates(directory="templates")
app.mount("/static", StaticFiles(directory="static"), name="static")

# In-memory process handles (can't serialize subprocess)
processes = {}  # task_id -> asyncio.subprocess.Process

CLAUDE_BIN = "/home/youruser/.local/bin/claude"
CODEX_BIN = "/home/youruser/.local/bin/codex"
DEFAULT_WORKDIR = "/home/youruser"

MANIFEST = {
    "name": "Nexus",
    "short_name": "Nexus",
    "start_url": "/",
    "display": "standalone",
    "background_color": "#0d1117",
    "theme_color": "#161b22",
    "orientation": "portrait",
    "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
}

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">
  <rect width="192" height="192" rx="32" fill="#0d1117"/>
  <g stroke="#58a6ff" stroke-width="1.5" stroke-linecap="round" opacity="0.4">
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
  <g fill="#58a6ff" opacity="0.85">
    <circle cx="96" cy="44" r="4.5"/>
    <circle cx="141" cy="70" r="4.5"/>
    <circle cx="141" cy="122" r="4.5"/>
    <circle cx="96" cy="148" r="4.5"/>
    <circle cx="51" cy="122" r="4.5"/>
    <circle cx="51" cy="70" r="4.5"/>
  </g>
  <circle cx="96" cy="96" r="8" fill="#58a6ff"/>
</svg>"""

SW_JS = """self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => clients.claim());
self.addEventListener('fetch', e => {
  if (e.request.method !== 'GET') return;
  e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
});
self.addEventListener('push', e => {
  let data = {title: 'Nexus', body: '任務已完成'};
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
              const body = (ev.result || '任務已完成').slice(0, 100);
              await self.registration.showNotification('Nexus 任務完成', {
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
    workdir: str = "/home/youruser"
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
    return templates.TemplateResponse("index.html", {"request": request})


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
        get_redis=get_redis,
        task_push=task_push,
        task_get_status=task_get_status,
        task_set_status=task_set_status,
        send_push_notification=send_push_notification,
        processes=processes,
        default_workdir=DEFAULT_WORKDIR,
        claude_bin=CLAUDE_BIN,
        codex_bin=CODEX_BIN,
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
            result_text = "任務已完成"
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
                                    await send_push_notification("Nexus 任務完成", result_text)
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

    proc = processes.pop(req.proc_id, None)
    if proc:
        try:
            proc.kill()
        except Exception:
            pass
    await task_set_status(r, req.proc_id, "aborted")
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
    try:
        claude, codex = await asyncio.gather(
            asyncio.to_thread(list_claude_sessions),
            asyncio.to_thread(list_codex_sessions),
        )
        sessions = claude + codex
        sessions.sort(key=lambda x: x["modified"], reverse=True)
        return {"sessions": sessions}
    except Exception as e:
        return {"sessions": [], "error": str(e)}


@app.get("/api/session/history")
async def session_history(session_id: str, source: str = "claude"):
    try:
        if source == "codex":
            path = find_codex_session_file(session_id)
            if not path:
                return Response(status_code=404)
            return {"messages": load_codex_history(path)}
        if source != "claude":
            return Response(status_code=400)
        path, _ = find_claude_session_file(session_id)
        return {"messages": load_claude_history(path)}
    except FileNotFoundError:
        return Response(status_code=404)
    except PermissionError:
        return Response(status_code=403)
    except Exception as e:
        return {"messages": [], "error": str(e)}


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
        )
        return

    await local_terminal_ws(websocket)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8089)
