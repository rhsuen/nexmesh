import asyncio
import json
import os
import socket
from typing import Optional

import httpx
from pydantic import BaseModel
from backend import acp
from backend.push import asks_user, describe, describe_ask, first_to_ask


class ChatRequest(BaseModel):
    message: str
    workdir: str
    session_id: str = ""
    node_id: str = "local"
    provider: str = "claude"
    client_task_id: str = ""
    model: str = ""
    options: dict = {}   # ACP settings by option id (mode, effort, ...)
    images: list = []    # [{mime, data(base64)}]
    context: dict = {}   # {dirs: [extra folders], system: text added to the agent's instructions}


class AbortRequest(BaseModel):
    proc_id: str


async def run_task(
    task_id: str,
    message: str,
    workdir: str,
    session_id: str,
    provider_name: str,
    model: str = "",
    options: Optional[dict] = None,
    images: Optional[list] = None,
    context: Optional[dict] = None,
    *,
    get_redis,
    task_push,
    task_get_status,
    task_set_status,
    send_push_notification,
    processes: dict,
    default_workdir: str,
):
    """Run one chat turn through the tool's ACP adapter and stream it to the UI."""
    r = await get_redis()
    result_text = ""
    failure = ""

    cwd = workdir if os.path.isdir(workdir) else default_workdir

    async def push(data: str):
        await task_push(r, task_id, data)
        if '"request_id"' in data:          # the agent waits for a yes or an answer: tell the phone
            try:
                ev = json.loads(data)
            except ValueError:
                return
            if asks_user(ev) and await first_to_ask(r, task_id, ev["request_id"]):
                title, body = describe_ask(cwd, socket.gethostname(), ev)
                asyncio.create_task(send_push_notification(title, body, f"ask-{task_id}"))
    chosen = dict(options or {})
    if model:
        chosen["model"] = model

    def register(proc):
        processes[task_id] = proc

    try:
        text, _, _ = await acp.run_turn(provider_name, message, cwd, session_id, chosen, task_id, push, register, images, context)
        if text:
            result_text = text[:100]
    except Exception as e:
        failure = str(e) or type(e).__name__
        await push(json.dumps({"type": "error", "message": failure}))
    finally:
        processes.pop(task_id, None)
        if await task_get_status(r, task_id) == "aborted":
            return
        await push(json.dumps({"type": "done"}))
        await task_set_status(r, task_id, "done")
        title, body = describe(cwd, socket.gethostname(), result_text, failure)
        await send_push_notification(title, body, f"task-{task_id}")


async def agent_headers(node: dict) -> dict:
    return {"Authorization": f"Bearer {node['token']}"}


async def route_chat_remote(node: dict, req: ChatRequest) -> dict:
    headers = await agent_headers(node)
    url = node["url"].rstrip("/")
    payload = {
        "message": req.message,
        "workdir": req.workdir,
        "session_id": req.session_id,
        "provider": req.provider,
        "client_task_id": req.client_task_id,
        "model": req.model,
        "options": req.options,
        "images": req.images,
        "context": req.context,
    }
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(f"{url}/api/chat", json=payload, headers=headers)
        resp.raise_for_status()
        return resp.json()
