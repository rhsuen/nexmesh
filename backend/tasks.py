import asyncio
import json
import os

import httpx
from pydantic import BaseModel
from backend.sessions import find_claude_session_file


class ChatRequest(BaseModel):
    message: str
    workdir: str
    session_id: str = ""
    node_id: str = "local"
    provider: str = "claude"
    client_task_id: str = ""


class AbortRequest(BaseModel):
    proc_id: str


def normalize_codex_event(line: str):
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


def filter_codex_stderr(stderr_text: str, session_id: str) -> str:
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


def build_task_cmd(provider: str, message: str, workdir: str, session_id: str, claude_bin: str, codex_bin: str):
    if provider == "codex":
        base = [
            codex_bin, "exec",
            "--json",
            "--skip-git-repo-check",
            "--dangerously-bypass-approvals-and-sandbox",
            "-C", workdir,
        ]
        if session_id:
            return [
                codex_bin, "exec", "resume",
                "--json",
                "--skip-git-repo-check",
                "--dangerously-bypass-approvals-and-sandbox",
                session_id,
                message,
            ]
        return base + [message]
    cmd = [
        claude_bin, "-p", message,
        "--dangerously-skip-permissions",
        "--output-format", "stream-json",
        "--verbose",
    ]
    if session_id:
        try:
            _, session_cwd = find_claude_session_file(session_id)
            # Only resume if running in the correct project directory
            if session_cwd and session_cwd == workdir:
                cmd.extend(["--resume", session_id])
            elif not session_cwd:
                # cwd unknown (e.g. project dir was renamed), skip resume
                pass
            # If cwd mismatch, skip resume to avoid Claude not finding the session
        except (FileNotFoundError, PermissionError):
            pass  # session not found locally, start fresh
    return cmd


async def run_task(
    task_id: str,
    message: str,
    workdir: str,
    session_id: str,
    provider: str,
    *,
    get_redis,
    task_push,
    task_get_status,
    task_set_status,
    send_push_notification,
    processes: dict,
    default_workdir: str,
    claude_bin: str,
    codex_bin: str,
):
    r = await get_redis()
    result_text = "任務已完成"
    provider_session_id = session_id
    saw_assistant_output = False

    async def push(data: str):
        await task_push(r, task_id, data)

    provider = provider if provider in {"claude", "codex"} else "claude"
    cwd = workdir if os.path.isdir(workdir) else default_workdir
    cmd = build_task_cmd(provider, message, cwd, session_id, claude_bin, codex_bin)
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
                    normalized, latest_text, discovered_session_id, codex_turn_completed = normalize_codex_event(line)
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
                err = filter_codex_stderr(err, provider_session_id)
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
        await send_push_notification("Nexus 任務完成", result_text)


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
    }
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(f"{url}/api/chat", json=payload, headers=headers)
        resp.raise_for_status()
        return resp.json()
