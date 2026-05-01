import asyncio
import json
import os
import stat
import uuid
from contextlib import asynccontextmanager
from typing import Optional
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, StreamingResponse, Response
from fastapi.staticfiles import StaticFiles
import pty, struct, termios
import fcntl as fcntl_lib
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from pywebpush import webpush, WebPushException
import redis.asyncio as aioredis
import httpx

@asynccontextmanager
async def lifespan(app: FastAPI):
    asyncio.create_task(_node_health_loop())
    asyncio.create_task(_cleanup_stale_tasks())
    yield

async def _cleanup_stale_tasks():
    # Mark any tasks left in 'running' state from a previous server instance as done.
    # Without this, the frontend reconnects to stale streams that never terminate.
    r = await get_redis()
    keys = []
    cursor = 0
    while True:
        cursor, batch = await r.scan(cursor, match="task:*:status", count=200)
        keys.extend(batch)
        if cursor == 0:
            break
    for key in keys:
        status = await r.get(key)
        if status == "running":
            task_id = key.split(":")[1]
            await r.set(key, "done")
            # Push a done event so the frontend receives it and clears activeTaskId
            await r.rpush(f"task:{task_id}:events", f"data: {json.dumps({'type': 'done'})}\n\n")
            await r.publish(f"task:{task_id}", "new")

app = FastAPI(lifespan=lifespan)
templates = Jinja2Templates(directory="templates")
app.mount("/static", StaticFiles(directory="static"), name="static")

# In-memory: only process handles (can't serialize subprocess)
processes = {}  # task_id -> asyncio.subprocess.Process

REDIS_URL = "redis://localhost:6379"
TASK_TTL = 86400  # 24 hours
IMPORTED_SESSIONS_KEY = "nexus:ui:imported_sessions"

# Global connection pool — shared across all requests
_redis_pool: Optional[aioredis.Redis] = None

async def get_redis() -> aioredis.Redis:
    global _redis_pool
    if _redis_pool is None:
        _redis_pool = aioredis.from_url(REDIS_URL, decode_responses=True, max_connections=20)
    return _redis_pool

async def task_push(r, task_id: str, data: str):
    event = f"data: {data}\n\n"
    await r.rpush(f"task:{task_id}:events", event)
    await r.publish(f"task:{task_id}", "new")
    await r.expire(f"task:{task_id}:events", TASK_TTL)

async def task_set_status(r, task_id: str, status: str):
    await r.set(f"task:{task_id}:status", status, ex=TASK_TTL)

async def task_get_status(r, task_id: str):
    return await r.get(f"task:{task_id}:status")

async def task_exists(r, task_id: str):
    return await r.exists(f"task:{task_id}:status")

# Web Push
VAPID_PRIVATE_KEY = "/home/youruser/claude-web/vapid_private.pem"
VAPID_PUBLIC_KEY = open("/home/youruser/claude-web/vapid_public.txt").read().strip()
VAPID_CLAIMS = {"sub": "mailto:admin@localhost"}
PUSH_SUBS_FILE = "/home/youruser/claude-web/push_subscriptions.json"

def load_push_subscriptions():
    try:
        with open(PUSH_SUBS_FILE) as f:
            return json.load(f)
    except Exception:
        return []

def save_push_subscriptions(subs):
    try:
        with open(PUSH_SUBS_FILE, "w") as f:
            json.dump(subs, f)
    except Exception:
        pass

push_subscriptions = load_push_subscriptions()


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

CLAUDE_BIN = "/home/youruser/.local/bin/claude"
CODEX_BIN = "/home/youruser/.local/bin/codex"
DEFAULT_WORKDIR = "/home/youruser"

class ChatRequest(BaseModel):
    message: str
    workdir: str = DEFAULT_WORKDIR
    session_id: str = ""
    node_id: str = "local"
    provider: str = "claude"
    client_task_id: str = ""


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

class AbortRequest(BaseModel):
    proc_id: str

def _normalize_codex_event(line: str):
    try:
        ev = json.loads(line)
    except Exception:
        return None, None, None, False

    et = ev.get("type")
    if et == "thread.started":
        thread_id = ev.get("thread_id")
        if thread_id:
            return json.dumps({"type": "system", "session_id": thread_id}), None, thread_id, False
    elif et == "item.completed":
        item = ev.get("item") or {}
        if item.get("type") == "agent_message" and item.get("text"):
            msg = {"role": "assistant", "content": [{"type": "text", "text": item["text"]}]}
            return json.dumps({"type": "assistant", "message": msg}), item["text"], None, False
    elif et == "error":
        return json.dumps({"type": "error", "message": ev.get("message", "Codex error")}), None, None, False
    elif et == "turn.failed":
        err = (ev.get("error") or {}).get("message", "Codex turn failed")
        return json.dumps({"type": "error", "message": err}), None, None, False
    elif et == "turn.completed":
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
    r = await get_redis()
    result_text = "任務已完成"
    provider_session_id = session_id
    saw_assistant_output = False

    async def push(data: str):
        await task_push(r, task_id, data)

    provider = provider if provider in {"claude", "codex"} else "claude"
    cwd = workdir if os.path.isdir(workdir) else DEFAULT_WORKDIR
    cmd = _build_task_cmd(provider, message, cwd, session_id)
    turn_completed = False
    codex_is_resume = provider == "codex" and bool(session_id)

    env = {**os.environ, "HOME": "/home/youruser"}

    try:
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            env=env,
            limit=4 * 1024 * 1024,
        )
        processes[task_id] = process

        async for raw in process.stdout:
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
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
            task_status = await task_get_status(r, task_id)
            aborted = task_status == "aborted"
            if err and not aborted and not (provider == "codex" and saw_assistant_output):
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
        task_status = await task_get_status(r, task_id)
        aborted = task_status == "aborted"
        if aborted:
            return
        if provider == "codex":
            await push(json.dumps({"type": "result", "result": result_text, "session_id": provider_session_id}))
        await push(json.dumps({"type": "done"}))
        await task_set_status(r, task_id, "done")
        # Web Push notification — run in thread to avoid blocking event loop
        if push_subscriptions:
            payload = json.dumps({"title": "Nexus 任務完成", "body": result_text})
            subs_snapshot = list(push_subscriptions)

            def _send_push():
                dead = []
                for sub in subs_snapshot:
                    try:
                        webpush(subscription_info=sub, data=payload,
                                vapid_private_key=VAPID_PRIVATE_KEY,
                                vapid_claims=VAPID_CLAIMS)
                    except WebPushException as e:
                        if "410" in str(e) or "404" in str(e):
                            dead.append(sub)
                    except Exception:
                        pass
                return dead

            dead = await asyncio.to_thread(_send_push)
            for sub in dead:
                push_subscriptions.remove(sub)
            if dead:
                save_push_subscriptions(push_subscriptions)

# ── Node registry helpers ────────────────────────────────────────────────────

LOCAL_NODE = {"id": "local", "name": "Local", "url": "", "status": "online"}

async def nodes_get_all(r) -> list:
    raw = await r.hgetall("nexus:nodes")
    nodes = []
    for v in raw.values():
        try:
            nodes.append(json.loads(v))
        except Exception:
            pass
    return nodes

async def node_get(r, node_id: str) -> Optional[dict]:
    raw = await r.hget("nexus:nodes", node_id)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None

async def node_save(r, node: dict):
    await r.hset("nexus:nodes", node["id"], json.dumps(node))

async def node_delete(r, node_id: str):
    await r.hdel("nexus:nodes", node_id)


# ── Node registry endpoints ──────────────────────────────────────────────────

class RegisterNodeRequest(BaseModel):
    name: str
    url: str
    token: str


@app.get("/api/nodes")
async def list_nodes():
    r = await get_redis()
    remote = await nodes_get_all(r)
    # Strip token from response
    safe = [{"id": n["id"], "name": n["name"], "url": n["url"], "status": n.get("status", "unknown")} for n in remote]
    return {"nodes": [LOCAL_NODE] + safe}


@app.post("/api/nodes")
async def register_node(req: RegisterNodeRequest):
    url = req.url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"{url}/api/health")
            resp.raise_for_status()
            health = resp.json()
    except Exception as e:
        return Response(
            content=json.dumps({"ok": False, "error": f"Health check failed: {e}"}),
            status_code=400,
            media_type="application/json",
        )

    node_id = health.get("node_id", str(uuid.uuid4()))
    node = {
        "id": node_id,
        "name": req.name or health.get("name", node_id),
        "url": url,
        "token": req.token,
        "status": "online",
    }
    r = await get_redis()
    await node_save(r, node)
    return {"ok": True, "node": {"id": node_id, "name": node["name"], "url": url, "status": "online"}}


@app.delete("/api/nodes/{node_id}")
async def delete_node(node_id: str):
    r = await get_redis()
    await node_delete(r, node_id)
    return {"ok": True}


class RotateTokenRequest(BaseModel):
    token: str


@app.post("/api/nodes/{node_id}/rotate-token")
async def rotate_node_token(node_id: str, req: RotateTokenRequest):
    r = await get_redis()
    node = await node_get(r, node_id)
    if not node:
        return Response(status_code=404)
    # Validate new token works before saving
    url = node["url"].rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"{url}/api/health",
                headers={"Authorization": f"Bearer {req.token}"},
            )
            # Health is unauthenticated on agent, just verify reachable
            resp.raise_for_status()
    except Exception as e:
        return Response(
            content=json.dumps({"ok": False, "error": f"Node unreachable with new token: {e}"}),
            status_code=400,
            media_type="application/json",
        )
    node["token"] = req.token
    await node_save(r, node)
    return {"ok": True}


# ── Node health check background task ────────────────────────────────────────

async def _node_health_loop():
    while True:
        await asyncio.sleep(60)
        try:
            r = await get_redis()
            nodes = await nodes_get_all(r)
            for node in nodes:
                url = node.get("url", "").rstrip("/")
                if not url:
                    continue
                try:
                    async with httpx.AsyncClient(timeout=5) as client:
                        resp = await client.get(f"{url}/api/health")
                        status = "online" if resp.status_code == 200 else "offline"
                except Exception:
                    status = "offline"
                if node.get("status") != status:
                    node["status"] = status
                    await node_save(r, node)
        except Exception:
            pass


# ── Remote task helpers ───────────────────────────────────────────────────────

async def _agent_headers(node: dict) -> dict:
    return {"Authorization": f"Bearer {node['token']}"}


async def route_chat_remote(node: dict, req: ChatRequest) -> dict:
    headers = await _agent_headers(node)
    url = node["url"].rstrip("/")
    payload = {
        "message": req.message,
        "workdir": req.workdir,
        "session_id": req.session_id,
        "provider": req.provider,
        "client_task_id": req.client_task_id,
    }
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(f"{url}/api/chat", json=payload, headers=headers)
        resp.raise_for_status()
        return resp.json()


class PushSubscription(BaseModel):
    subscription: dict

@app.get("/api/push/vapid-public-key")
async def vapid_public_key():
    return {"key": VAPID_PUBLIC_KEY}

@app.post("/api/push/subscribe")
async def push_subscribe(req: PushSubscription):
    sub = req.subscription
    if sub not in push_subscriptions:
        push_subscriptions.append(sub)
        save_push_subscriptions(push_subscriptions)
    return {"ok": True}

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.post("/api/chat")
async def chat(req: ChatRequest):
    r = await get_redis()

    if req.node_id and req.node_id != "local":
        node = await node_get(r, req.node_id)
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
        # Store task-to-node mapping so stream/abort know where to forward
        await r.set(f"nexus:task:{task_id}:node", req.node_id, ex=TASK_TTL)
        return {"task_id": task_id, "node_id": req.node_id}

    task_id = req.client_task_id or str(uuid.uuid4())
    await task_set_status(r, task_id, "running")
    asyncio.create_task(run_task(task_id, req.message, req.workdir, req.session_id, req.provider))
    return {"task_id": task_id, "node_id": "local"}

@app.get("/api/stream/{task_id}")
async def stream_task(task_id: str):
    r = await get_redis()

    node_id = await r.get(f"nexus:task:{task_id}:node")
    if node_id and node_id != "local":
        # Proxy SSE stream from remote agent
        node = await node_get(r, node_id)
        if not node:
            return Response(status_code=404)

        headers = await _agent_headers(node)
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
                                    if push_subscriptions:
                                        payload = json.dumps({"title": "Nexus 任務完成", "body": result_text})
                                        subs_snapshot = list(push_subscriptions)

                                        def _send_push():
                                            dead = []
                                            for sub in subs_snapshot:
                                                try:
                                                    webpush(subscription_info=sub, data=payload,
                                                            vapid_private_key=VAPID_PRIVATE_KEY,
                                                            vapid_claims=VAPID_CLAIMS)
                                                except WebPushException as e:
                                                    if "410" in str(e) or "404" in str(e):
                                                        dead.append(sub)
                                                except Exception:
                                                    pass
                                            return dead

                                        dead = await asyncio.to_thread(_send_push)
                                        for s in dead:
                                            push_subscriptions.remove(s)
                                        if dead:
                                            save_push_subscriptions(push_subscriptions)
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
        sub = r.pubsub()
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
                    # Guarantee the frontend always receives a done event so it
                    # clears activeTaskId even if the task ended without one.
                    yield f"data: {json.dumps({'type': 'done'})}\n\n"
                    break
                if status == "aborted":
                    yield f"data: {json.dumps({'type': 'aborted'})}\n\n"
                    break

                try:
                    msg = await asyncio.wait_for(sub.get_message(ignore_subscribe_messages=True, timeout=1), timeout=30)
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
        node = await node_get(r, node_id)
        if node:
            try:
                headers = await _agent_headers(node)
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


@app.api_route("/api/proxy/{node_id}/{path:path}", methods=["GET", "POST", "DELETE", "PUT", "PATCH"])
async def proxy(node_id: str, path: str, request: Request):
    r = await get_redis()
    node = await node_get(r, node_id)
    if not node:
        return Response(status_code=404)

    headers = await _agent_headers(node)
    url = node["url"].rstrip("/")
    target = f"{url}/{path}"
    params = dict(request.query_params)
    body = await request.body()

    try:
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


# terminal_sessions: session_id -> {master_fd, process, scrollback, waiters}
terminal_sessions = {}
MAX_SCROLLBACK = 64 * 1024  # 64KB

async def _terminal_reader(session_id: str):
    """Background task: reads pty output, stores in scrollback, notifies waiters."""
    sess = terminal_sessions.get(session_id)
    if not sess:
        return
    loop = asyncio.get_running_loop()
    master_fd = sess['master_fd']
    while True:
        fut = loop.create_future()
        def on_readable(fd=master_fd, f=fut):
            loop.remove_reader(fd)
            try:
                data = os.read(fd, 4096)
                if not f.done(): f.set_result(data)
            except OSError as e:
                if not f.done(): f.set_exception(e)
        loop.add_reader(master_fd, on_readable)
        try:
            data = await fut
        except (OSError, asyncio.CancelledError):
            loop.remove_reader(master_fd)
            break
        if not data:
            break
        sess['scrollback'] += data
        if len(sess['scrollback']) > MAX_SCROLLBACK:
            sess['scrollback'] = sess['scrollback'][-MAX_SCROLLBACK:]
        for w in list(sess['waiters']):
            w.set()
    # bash exited — clean up session
    terminal_sessions.pop(session_id, None)

CLAUDE_SESSIONS_DIR = "/home/youruser/.claude/projects/-home-youruser"
CODEX_SESSIONS_DIR = "/home/youruser/.codex/sessions"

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
    for fname in os.listdir(CLAUDE_SESSIONS_DIR):
        if not fname.endswith(".jsonl"):
            continue
        session_id = fname[:-6]
        fpath = os.path.join(CLAUDE_SESSIONS_DIR, fname)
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

def _find_claude_session_file(session_id: str) -> str:
    fname = session_id + ".jsonl"
    fpath = os.path.join(CLAUDE_SESSIONS_DIR, fname)
    real = os.path.realpath(fpath)
    if not real.startswith(CLAUDE_SESSIONS_DIR):
        raise PermissionError("invalid path")
    return real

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
async def list_sessions():
    try:
        sessions = _list_claude_sessions() + _list_codex_sessions()
        sessions.sort(key=lambda x: x["modified"], reverse=True)
        return {"sessions": sessions}
    except Exception as e:
        return {"sessions": [], "error": str(e)}

@app.get("/api/session/history")
async def session_history(session_id: str, source: str = "claude"):
    try:
        if source == "codex":
            path = _find_codex_session_file(session_id)
            if not path:
                return Response(status_code=404)
            return {"messages": _load_codex_history(path)}
        if source != "claude":
            return Response(status_code=400)
        path = _find_claude_session_file(session_id)
        return {"messages": _load_claude_history(path)}
    except FileNotFoundError:
        return Response(status_code=404)
    except PermissionError:
        return Response(status_code=403)
    except Exception as e:
        return {"messages": [], "error": str(e)}


@app.get("/api/ui/imported-sessions")
async def get_imported_sessions():
    try:
        r = await get_redis()
        raw = await r.get(IMPORTED_SESSIONS_KEY)
        if not raw:
            return {"sessions": []}
        data = json.loads(raw)
        if not isinstance(data, list):
            return {"sessions": []}
        sessions = []
        for item in data:
            if not isinstance(item, dict):
                continue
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
        r = await get_redis()
        await r.set(IMPORTED_SESSIONS_KEY, json.dumps(sessions))
        return {"ok": True, "count": len(sessions)}
    except Exception as e:
        return {"ok": False, "error": str(e)}

@app.get("/api/files")
async def list_files(path: str = DEFAULT_WORKDIR):
    real = os.path.realpath(path)
    if not real.startswith("/home/youruser"):
        real = DEFAULT_WORKDIR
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
async def mkdir(req: MkdirRequest):
    parent = os.path.realpath(req.path)
    if not parent.startswith("/home/youruser"):
        return Response(status_code=403)
    name = req.name.strip().replace("/", "").replace("\0", "")
    if not name:
        return {"ok": False, "error": "名稱不能為空"}
    new_dir = os.path.join(parent, name)
    try:
        os.makedirs(new_dir, exist_ok=True)
        return {"ok": True, "path": new_dir}
    except Exception as e:
        return {"ok": False, "error": str(e)}

@app.get("/api/file/content")
async def file_content(path: str):
    real = os.path.realpath(path)
    if not real.startswith("/home/youruser"):
        return Response(status_code=403)
    try:
        if os.path.getsize(real) > 1024 * 1024:
            return {"content": None, "error": "檔案太大（>1MB）"}
        with open(real, "r", errors="replace") as f:
            return {"content": f.read(), "path": real}
    except Exception as e:
        return {"content": None, "error": str(e)}

async def _proxy_terminal_ws(websocket: WebSocket, node_id: str, session_id: str):
    import websockets as _ws
    r = await get_redis()
    node = await node_get(r, node_id)
    if not node:
        await websocket.close(1008)
        return
    token = node.get("token", "")
    base = node["url"].rstrip("/").replace("https://", "wss://").replace("http://", "ws://")
    url = f"{base}/ws/terminal" + (f"?session_id={session_id}" if session_id else "")
    try:
        async with _ws.connect(url, additional_headers={"Authorization": f"Bearer {token}"}) as remote:
            async def to_remote():
                try:
                    while True:
                        msg = await websocket.receive()
                        if msg['type'] == 'websocket.disconnect':
                            break
                        if msg.get('bytes'):
                            await remote.send(msg['bytes'])
                        elif msg.get('text'):
                            await remote.send(msg['text'])
                except Exception:
                    pass
                try: await remote.close()
                except Exception: pass
            async def to_client():
                try:
                    async for msg in remote:
                        if isinstance(msg, bytes):
                            await websocket.send_bytes(msg)
                        else:
                            await websocket.send_text(msg)
                except Exception:
                    pass
            t1 = asyncio.create_task(to_remote())
            t2 = asyncio.create_task(to_client())
            await asyncio.wait([t1, t2], return_when=asyncio.FIRST_COMPLETED)
            t1.cancel(); t2.cancel()
    except Exception as e:
        try: await websocket.send_text(json.dumps({"type": "error", "message": str(e)}))
        except Exception: pass
        try: await websocket.close()
        except Exception: pass


@app.websocket("/ws/terminal")
async def terminal_ws(websocket: WebSocket):
    await websocket.accept()
    loop = asyncio.get_running_loop()

    # Get or create session
    params = dict(websocket.query_params)
    session_id = params.get('session_id', '')
    node_id = params.get('node_id', 'local')

    if node_id and node_id != 'local':
        await _proxy_terminal_ws(websocket, node_id, session_id)
        return

    sess = terminal_sessions.get(session_id) if session_id else None

    if not sess:
        # New session
        session_id = str(uuid.uuid4())
        master_fd, slave_fd = pty.openpty()
        fcntl_lib.ioctl(master_fd, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 80, 0, 0))
        env = {**os.environ, 'TERM': 'xterm-256color', 'HOME': '/home/youruser', 'SHELL': '/bin/bash'}
        process = await asyncio.create_subprocess_exec(
            '/bin/bash', '--login',
            stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
            env=env, cwd='/home/youruser',
        )
        os.close(slave_fd)
        sess = {'master_fd': master_fd, 'process': process, 'scrollback': b'', 'waiters': []}
        terminal_sessions[session_id] = sess
        asyncio.create_task(_terminal_reader(session_id))

    # Send session_id to client
    await websocket.send_text(json.dumps({'type': 'session_id', 'session_id': session_id}))

    # Replay scrollback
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
                try:
                    await websocket.send_bytes(chunk)
                except Exception:
                    break
                sent += len(chunk)
            if session_id not in terminal_sessions:
                break
            try:
                await asyncio.wait_for(waiter.wait(), timeout=30)
            except asyncio.TimeoutError:
                pass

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
        out_task.cancel()
        in_task.cancel()
        try: sess['waiters'].remove(waiter)
        except ValueError: pass
        # Do NOT kill process — session stays alive for reconnection

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8089)
