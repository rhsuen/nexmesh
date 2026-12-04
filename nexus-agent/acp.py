"""Run one Claude turn through the Agent Client Protocol (ACP).

The hub starts the ACP adapter for Claude as a subprocess and talks JSON-RPC
over its stdin/stdout. The adapter drives the user's own `claude` binary, so
the existing login is reused. ACP updates are translated into the events the
web UI already understands (system, text_start, text_delta, assistant, result),
so the frontend does not change.

ACP is used only when the adapter and a Node.js 22+ runtime are installed;
otherwise the caller falls back to the plain CLI path.
"""
import asyncio
from urllib.parse import quote
import json
import os
import shlex
import re
import time
import uuid
from typing import Awaitable, Callable, Optional, Tuple

try:
    from backend.config import (
        ACP_ADAPTER, ACP_CODEX_ADAPTER, ACP_NODE, AGY_BIN, CLAUDE_BIN, CODEX_BIN, DATA_DIR, GEMINI_BIN, HOME, OPENCODE_BIN,
        USE_ACP)
except ImportError:  # copied next to the standalone agent, which has its own acp_settings.py
    from acp_settings import (
        ACP_ADAPTER, ACP_CODEX_ADAPTER, ACP_NODE, AGY_BIN, CLAUDE_BIN, CODEX_BIN, DATA_DIR, GEMINI_BIN, HOME, OPENCODE_BIN,
        USE_ACP)


# Off by default: Claude makes one extra model request per turn to predict what you will send next.
SUGGESTIONS = os.environ.get("NEXUS_ACP_SUGGESTIONS") == "1"



def _descendants(pid: int) -> list:
    """Every process below pid, found through /proc (no extra package needed)."""
    parents = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return []
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as f:
                data = f.read()
            parents[int(name)] = int(data[data.rindex(b")") + 2:].split()[1])   # field 4: parent pid
        except (OSError, ValueError, IndexError):
            continue
    found, frontier = [], [pid]
    while frontier:
        current = frontier.pop()
        for child, parent in parents.items():
            if parent == current and child not in found:
                found.append(child)
                frontier.append(child)
    return found


def kill_tree(process) -> None:
    """Kill an agent and everything it started. Killing only the agent leaves its helpers (the
    claude or opencode it launched, node servers) running on their own, and they add up."""
    if process.returncode is not None:
        return
    victims = _descendants(process.pid)   # listed first: they are re-parented once the parent is gone
    for pid in victims + [process.pid]:
        try:
            os.kill(pid, 9)
        except (ProcessLookupError, PermissionError):
            pass
    try:   # anything left in the agent's own process group
        os.killpg(process.pid, 9)
    except (ProcessLookupError, PermissionError):
        pass


class Agent:
    """One ACP-speaking tool and how to start it."""

    def __init__(self, name, label, desc, argv, env=None, defaults=None, needs_node=True, login=None,
                 web_login=False):
        self.name, self.label, self.desc = name, label, desc
        self.login = login or []   # the CLI command that signs in, to run in a terminal
        # The login command only prints a link (and a code to paste back, or a code to type on the
        # page), so the page can run it for you: see login_start. Menus that need arrow keys
        # (gemini, opencode) stay in the terminal.
        self.web_login = web_login and bool(self.login)
        self._argv = argv
        self.env = env or {}
        self.defaults = defaults or {}   # options set before the user's own, e.g. run without prompts
        self.needs_node = needs_node

    def argv(self) -> list:
        return self._argv()

    def available(self) -> bool:
        if not USE_ACP:
            return False
        argv = self.argv()
        if self.needs_node:
            return bool(ACP_NODE) and os.path.isfile(ACP_NODE) and os.path.isfile(argv[1])
        return os.path.isfile(argv[0])


AGENTS = {
    "claude": Agent(
        "claude", "Claude", "Claude through ACP: model, thinking effort and tool approvals.",
        lambda: [ACP_NODE, ACP_ADAPTER], env={"CLAUDE_CODE_EXECUTABLE": CLAUDE_BIN},
        defaults={"mode": "bypassPermissions"}, login=[CLAUDE_BIN, "auth", "login"], web_login=True),
    "codex": Agent(
        "codex", "Codex", "Codex through ACP: model, reasoning effort and approval modes.",
        lambda: [ACP_NODE, ACP_CODEX_ADAPTER], defaults={"mode": "agent-full-access"},
        login=[CODEX_BIN, "login", "--device-auth"], web_login=True),
    "opencode": Agent(
        "opencode", "OpenCode", "OpenCode through ACP: any model it has configured.",
        lambda: [OPENCODE_BIN, "acp"], needs_node=False, login=[OPENCODE_BIN, "auth", "login"]),
    "gemini": Agent(
        "gemini", "Gemini", "Gemini CLI through ACP.",
        lambda: [GEMINI_BIN, "--acp"], needs_node=False, login=[GEMINI_BIN]),
    # Google's Antigravity CLI has its own ACP server (`agy acp`). `agy acp --login` signs in with
    # Google in a terminal and exits; the server then reuses those credentials.
    "antigravity": Agent(
        "antigravity", "Antigravity", "Google's Antigravity CLI through ACP.",
        lambda: [AGY_BIN, "acp"], needs_node=False, login=[AGY_BIN, "acp", "--login"], web_login=True),
}


def get_agent(name: str) -> Optional[Agent]:
    agent = AGENTS.get(name)
    return agent if agent and agent.available() else None


def available(name: str = "claude") -> bool:
    return get_agent(name) is not None


_CHOICE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
_VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]/\-]{0,119}$")


def valid_model(name) -> bool:
    """A value that is safe to hand to an adapter: plain text, never starting with a dash."""
    return isinstance(name, str) and bool(_VALUE.match(name))


def valid_choice(value: str) -> bool:
    return bool(value) and bool(_CHOICE.match(value))


class AcpError(Exception):
    def __init__(self, message: str, code=None):
        super().__init__(message)
        self.code = code


def is_auth_error(exc: Exception) -> bool:
    """ACP reports a missing login as error -32000 \"Authentication required\"."""
    text = str(exc).lower()
    return getattr(exc, "code", None) == -32000 or "authentication required" in text or "not logged in" in text


class AcpConnection:
    """Minimal JSON-RPC 2.0 client over a subprocess's stdio."""

    def __init__(self, process: asyncio.subprocess.Process, on_update, on_request):
        self.process = process
        self._on_update = on_update
        self._on_request = on_request
        self._next_id = 0
        self._pending: dict = {}
        self.on_notification = None
        self._handlers: dict = {}   # requests from the agent that are still being answered
        self._reader = asyncio.create_task(self._read_loop())

    async def _send(self, message: dict):
        self.process.stdin.write((json.dumps(message) + "\n").encode())
        await self.process.stdin.drain()

    async def notify(self, method: str, params: dict):
        await self._send({"jsonrpc": "2.0", "method": method, "params": params})

    async def call(self, method: str, params: dict, timeout: Optional[float] = None):
        self._next_id += 1
        request_id = self._next_id
        future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        await self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        try:
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            self._pending.pop(request_id, None)
            try:   # tell the agent we stopped waiting
                await self.notify("$/cancel_request", {"requestId": request_id})
            except Exception:
                pass
            raise

    async def _read_loop(self):
        try:
            async for raw in self.process.stdout:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                await self._dispatch(message)
        finally:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(AcpError("ACP adapter exited"))

    async def _dispatch(self, message: dict):
        if "method" in message and "id" in message:  # request from the agent
            # answered in its own task: a question to the user must not stop us reading the agent's output
            task = asyncio.create_task(self._answer(message))
            self._handlers[message["id"]] = task

            def finished(t, i=message["id"]):
                self._handlers.pop(i, None)
                if t.cancelled():   # cancelled before it started, so _answer never got to reply
                    asyncio.ensure_future(self._send({"jsonrpc": "2.0", "id": i,
                                                      "error": {"code": -32800, "message": "Request cancelled"}}))
            task.add_done_callback(finished)
        elif "method" in message:  # notification
            params = message.get("params") or {}
            if message["method"] == "session/update":
                await self._on_update(params.get("update") or {}, params.get("sessionId"))
            elif self.on_notification and message["method"] in ("elicitation/complete", "auth/status_update"):
                await self.on_notification(message["method"], params)
            elif message["method"] == "$/cancel_request":
                task = self._handlers.get(params.get("requestId"))
                if task:
                    task.cancel()
        elif "id" in message:  # response
            future = self._pending.pop(message["id"], None)
            if future and not future.done():
                if "error" in message:
                    err = message["error"] or {}
                    future.set_exception(AcpError(err.get("message") or str(err), err.get("code")))
                else:
                    future.set_result(message.get("result") or {})

    async def _answer(self, message: dict):
        try:
            result = await self._on_request(message["method"], message.get("params") or {})
            reply = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        except asyncio.CancelledError:
            reply = {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32800, "message": "Request cancelled"}}
        except Exception as exc:
            reply = {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": str(exc)}}
        try:
            await self._send(reply)
        except Exception:
            pass

    async def close(self):
        for task in list(self._handlers.values()):
            task.cancel()
        self._reader.cancel()
        kill_tree(self.process)
        await self.process.wait()


class EventTranslator:
    """Turns ACP session updates into the UI's event JSON strings."""

    def __init__(self, push: Callable[[str], Awaitable[None]]):
        self._push = push
        self._text_open = False
        self._text_index = 0
        self._announced: set = set()
        self._calls: dict = {}
        self.text = ""          # last assistant text, for the notification
        self.cost = 0.0
        self.context_size = 0
        self.saw_output = False
        self.commands: list = []
        self.accept_config = False   # set once the user's own settings are applied
        self.info: dict = {}    # session_id, cwd, model, mode: filled in by run_turn
        self.main_sid = ""
        self.last_event = time.time()
        self.suggested = False
        self._plans: dict = {}
        self._children: dict = {}

    async def emit_init(self):
        """The same init event the UI used to get from the CLI: model, mode and slash commands."""
        if not self.info.get("session_id"):
            return
        await self._push(json.dumps({
            "type": "system", "subtype": "init", "session_id": self.info["session_id"],
            "model": self.info.get("model", ""), "cwd": self.info.get("cwd", ""),
            "permissionMode": self.info.get("mode", ""), "slash_commands": self.commands,
        }, ensure_ascii=False))

    async def notification(self, method: str, params: dict):
        if method == "elicitation/complete":
            await self._push(json.dumps({"type": "elicitation_complete", "elicitation_id": str(params.get("elicitationId") or "")}))
        elif method == "auth/status_update":
            await self._push(json.dumps({"type": "auth_status", "state": str(params.get("state") or ""),
                                         "accounts": [{"label": a.get("label"), "email": a.get("email")}
                                                      for a in params.get("accounts") or [] if isinstance(a, dict)]}))

    def end_text(self):
        if self._text_open:
            self._text_open = False
            self._text_index += 1

    def children_running(self) -> bool:
        return any(c["state"] == "running" for c in self._children.values())

    async def settle(self, quiet: float = 3.0, limit: float = 900.0):
        """Subagents work in the background: stay until they are done and the agent has had its say."""
        if not self._children:
            return
        began = time.time()
        while time.time() - began < limit:
            if not self.children_running() and time.time() - self.last_event >= quiet:
                return
            await asyncio.sleep(0.5)

    async def handle(self, update: dict, session_id=None):
        self.last_event = time.time()
        kind = update.get("sessionUpdate")
        if session_id and self.main_sid and session_id != self.main_sid:
            await self._child(update, session_id)   # a subagent's own session: shown inside its card
            return
        if kind == "agent_message_chunk":
            content = update.get("content") or {}
            if content.get("type") == "text" and content.get("text"):
                await self._text(content["text"])
            elif content.get("type") == "image" and content.get("data"):
                await self._image(content)
        elif kind == "agent_thought_chunk":
            content = update.get("content") or {}
            if content.get("type") == "text" and content.get("text"):
                await self._push(json.dumps({"type": "thinking_delta", "text": content["text"]}, ensure_ascii=False))
        elif kind in ("config_option_update", "current_mode_update") and self.accept_config:
            changes = {}
            if kind == "current_mode_update" and update.get("currentModeId"):
                changes["mode"] = update["currentModeId"]
            for o in update.get("configOptions") or []:
                if isinstance(o, dict) and o.get("id") and isinstance(o.get("currentValue"), (str, bool)):
                    value = o["currentValue"]
                    changes[o["id"]] = ("true" if value else "false") if isinstance(value, bool) else value
            if changes:
                await self._push(json.dumps({"type": "config_update", "changes": changes}))
        elif kind == "notice":
            await self._push(json.dumps({"type": "notice", "severity": str(update.get("severity") or "info"),
                                         "title": str(update.get("title") or ""),
                                         "description": str(update.get("description") or "")}, ensure_ascii=False))
        elif kind == "session_info_update":
            if isinstance(update.get("title"), str) and update["title"].strip():
                await self._push(json.dumps({"type": "session_title", "title": update["title"].strip()},
                                            ensure_ascii=False))
        elif kind == "plan":
            entries = [{"content": str(e.get("content", "")), "status": e.get("status", "pending"),
                        "priority": e.get("priority", "medium")}
                       for e in update.get("entries") or [] if isinstance(e, dict)]
            await self._push(json.dumps({"type": "plan", "entries": entries}, ensure_ascii=False))
        elif kind in ("plan_update", "plan_removed"):
            await self._plan_operation(kind, update)
        elif kind == "compaction_update":
            status = update.get("status")
            title = {"in_progress": "Compacting the conversation…", "completed": "Conversation compacted",
                     "failed": "Compaction failed", "cancelled": "Compaction cancelled"}.get(status, "Compaction " + str(status))
            await self._push(json.dumps({"type": "notice", "severity": "error" if status == "failed" else "info",
                                         "title": title, "description": str(update.get("error") or "")},
                                        ensure_ascii=False))
        elif kind == "subagent_update":
            await self._child_info(update)
        elif kind == "prompt_suggestions_update":
            items = []
            for sug in update.get("suggestions") or []:
                blocks = (sug or {}).get("prompt") or []
                text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
                if text:
                    items.append(text[:300])
            self.suggested = True
            await self._push(json.dumps({"type": "suggestions", "items": items[:4]}, ensure_ascii=False))
        elif kind in ("tool_call", "tool_call_update"):
            await self._tool(update)
        elif kind == "usage_update":
            cost = update.get("cost") or {}
            if isinstance(cost.get("amount"), (int, float)):
                self.cost = float(cost["amount"])
            if isinstance(update.get("size"), int):
                self.context_size = update["size"]
            rate = (update.get("_meta") or {}).get("_claude/rateLimit")
            if isinstance(rate, dict):
                await self._push(json.dumps({"type": "rate_limit_event", "rate_limit_info": rate}))
        elif kind == "available_commands_update":
            names = [c.get("name") for c in update.get("availableCommands") or [] if isinstance(c, dict) and c.get("name")]
            if names != self.commands:
                self.commands = names
                await self.emit_init()

    async def _plan_operation(self, kind: str, update: dict):
        if kind == "plan_removed":
            await self._push(json.dumps({"type": "plan_removed", "plan_id": str(update.get("planId") or "")}))
            return
        plan = update.get("plan") or {}
        plan_id = str(plan.get("planId") or "")
        if plan.get("type") == "markdown":
            await self._push(json.dumps({"type": "plan", "plan_id": plan_id, "markdown": str(plan.get("markdown") or plan.get("text") or ""),
                                         "entries": []}, ensure_ascii=False))
            return
        entries = [{"content": str(e.get("content", "")), "status": e.get("status", "pending"),
                    "priority": e.get("priority", "medium")}
                   for e in plan.get("entries") or [] if isinstance(e, dict)]
        await self._push(json.dumps({"type": "plan", "plan_id": plan_id, "entries": entries}, ensure_ascii=False))

    async def _child_info(self, update: dict):
        sid = update.get("sessionId")
        if not sid:
            return
        child = self._children.setdefault(sid, {"title": "", "state": "running", "activity": ""})
        if update.get("title"):
            child["title"] = str(update["title"])
        state = update.get("state")
        if isinstance(state, dict) and state.get("state"):
            child["state"] = str(state["state"])
        await self._push_child(sid)

    async def _child(self, update: dict, sid: str):
        child = self._children.setdefault(sid, {"title": "", "state": "running", "activity": ""})
        kind = update.get("sessionUpdate")
        if kind in ("tool_call", "tool_call_update") and update.get("title"):
            child["activity"] = str(update["title"])[:120]
        elif kind == "agent_message_chunk" and (update.get("content") or {}).get("type") == "text":
            child["activity"] = ((child["activity"] if child.get("texting") else "") + update["content"]["text"])[-160:]
            child["texting"] = True
        else:
            return
        if kind != "agent_message_chunk":
            child["texting"] = False
        await self._push_child(sid)

    async def _push_child(self, sid: str):
        child = self._children[sid]
        await self._push(json.dumps({"type": "subagent", "id": sid, "title": child["title"], "state": child["state"],
                                     "activity": child["activity"]}, ensure_ascii=False))

    async def _text(self, chunk: str):
        if not self._text_open:
            self._text_open = True
            self.text = ""
            await self._push(json.dumps({"type": "text_start", "index": self._text_index}))
        self.text += chunk
        self.saw_output = True
        await self._push(json.dumps(
            {"type": "text_delta", "index": self._text_index, "text": chunk}, ensure_ascii=False))

    async def _image(self, content: dict):
        if len(content["data"]) > MAX_AGENT_IMAGE_B64:
            return
        if self._text_open:
            self._text_open = False
            self._text_index += 1
        self.saw_output = True
        await self._push(json.dumps({"type": "agent_image", "mime": content.get("mimeType") or "image/png",
                                     "data": content["data"]}))

    async def _tool(self, update: dict):
        call_id = update.get("toolCallId")
        if not call_id:
            return
        seen = self._calls.setdefault(call_id, {"input": {}, "title": "", "kind": "", "diffs": [], "output": "",
                                                "status": "", "sent_result": False, "images": []})
        if isinstance(update.get("rawInput"), dict) and update["rawInput"]:
            seen["input"] = update["rawInput"]
        if update.get("title"):
            seen["title"] = update["title"]
        if update.get("kind"):
            seen["kind"] = update["kind"]
        if update.get("status"):
            seen["status"] = update["status"]
        diffs, text, pics = tool_content(update.get("content"))
        if diffs:
            seen["diffs"] = diffs
        if pics:
            seen["images"] = pics
        raw_output = update.get("rawOutput")
        if isinstance(raw_output, str) and raw_output.strip():
            seen["output"] = raw_output
        elif text and update.get("status") in ("completed", "failed"):
            seen["output"] = text
        meta = (update.get("_meta") or {}).get("claudeCode") or {}
        done = seen["status"] in ("completed", "failed")

        if call_id not in self._announced:
            if meta.get("toolName"):
                # Claude sends an empty input first and fills it in; show the call as soon as it has one.
                if not seen["input"]:
                    return
                name, shown = meta["toolName"], seen["input"]
            else:
                # Other agents describe the call in pieces; show it once it has finished.
                if not done:
                    return
                name = seen["kind"] or seen["title"] or "Tool"
                shown = {"title": seen["title"], **seen["input"]} if seen["title"] else (seen["input"] or {"title": name})
            self._announced.add(call_id)
            if self._text_open:
                self._text_open = False
                self._text_index += 1
            self.saw_output = True
            block = {"type": "tool_use", "id": call_id, "name": name, "input": shown}
            await self._push(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [block]}},
                                        ensure_ascii=False))

        if done and not seen["sent_result"]:
            seen["sent_result"] = True
            await self._push(json.dumps({
                "type": "tool_result", "id": call_id, "status": seen["status"],
                "output": clip_output(seen["output"]), "diffs": seen["diffs"], "images": seen["images"],
            }, ensure_ascii=False))
            self._calls.pop(call_id, None)


MAX_OUTPUT = 20000
MAX_AGENT_IMAGE_B64 = 4 * 1024 * 1024   # characters of base64


def clip_output(text: str) -> str:
    text = (text or "").strip()
    if text.startswith("```"):                      # some adapters wrap output in a code fence
        lines = text.split("\n")
        if len(lines) >= 2 and lines[-1].strip() == "```":
            text = "\n".join(lines[1:-1])
    return text[:MAX_OUTPUT] + ("\n… (output cut)" if len(text) > MAX_OUTPUT else "")


def tool_content(content):
    """Split a tool call's content into file diffs and plain text output."""
    diffs, texts, images = [], [], []
    for item in content if isinstance(content, list) else []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "diff" and item.get("path"):
            diffs.append({"path": str(item["path"]), "old": item.get("oldText"), "new": item.get("newText") or ""})
        elif item.get("type") == "content":
            inner = item.get("content") or {}
            if inner.get("type") == "text" and inner.get("text"):
                texts.append(inner["text"])
            elif inner.get("type") == "image" and inner.get("data") and len(inner["data"]) <= MAX_AGENT_IMAGE_B64:
                images.append({"mime": inner.get("mimeType") or "image/png", "data": inner["data"]})
    return diffs[:20], "\n".join(texts), images[:4]


# Turns in progress: task_id -> {"conn", "sid"}, so a stop request can reach the agent.
ACTIVE: dict = {}


async def cancel(task_id: str) -> bool:
    """Ask the agent to stop the turn (ACP session/cancel). False if it is not running.

    Pending permission questions are answered "cancelled" as the protocol requires, and the
    adapter is killed if it has not finished a few seconds later.
    """
    entry = ACTIVE.get(task_id)
    if not entry:
        return False
    for (tid, _), future in list(PENDING.items()):
        if tid == task_id and not future.done():
            future.set_result("" if not getattr(future, "form", False) else {"action": "cancel"})
    try:
        await entry["conn"].notify("session/cancel", {"sessionId": entry["sid"]})
    except Exception:
        return False

    async def force_stop():
        await asyncio.sleep(8)
        if ACTIVE.get(task_id) is entry and entry["conn"].process.returncode is None:
            kill_tree(entry["conn"].process)

    asyncio.create_task(force_stop())
    return True


# Permission questions waiting for the user: (task_id, request_id) -> Future.
PENDING: dict = {}


def answer_permission(task_id: str, request_id: str, option_id: str) -> bool:
    """Resolve a pending question. option_id "" means the user cancelled."""
    future = PENDING.get((task_id, request_id))
    if not future or future.done():
        return False
    future.set_result(option_id)
    return True


def answer_elicitation(task_id: str, request_id: str, action: str, content) -> bool:
    """Resolve a pending form: action is accept, decline or cancel."""
    future = PENDING.get((task_id, request_id))
    if not future or future.done() or not getattr(future, "form", False):
        return False
    action = action if action in ("accept", "decline", "cancel") else "cancel"
    future.set_result({"action": action, **({"content": content} if action == "accept" and isinstance(content, dict) else {})})
    return True


def form_fields(schema: dict) -> list:
    """The fields of an elicitation form, in a flat shape the page can draw."""
    fields = []
    required = set(schema.get("required") or [])
    for key, spec in (schema.get("properties") or {}).items():
        if not isinstance(spec, dict):
            continue
        choices = lambda items: [{"value": o.get("const"), "label": o.get("title") or str(o.get("const")),
                                  "desc": o.get("description") or ""}
                                 for o in items if isinstance(o, dict) and "const" in o]
        field = {"key": key, "title": spec.get("title") or "", "desc": spec.get("description") or "",
                 "required": key in required, "default": spec.get("default")}
        if spec.get("type") == "array" and isinstance(spec.get("items"), dict):
            items = spec["items"].get("anyOf") or spec["items"].get("oneOf")
            if items is None and isinstance(spec["items"].get("enum"), list):
                items = [{"const": v} for v in spec["items"]["enum"]]
            field.update(kind="multi", choices=choices(items or []))
        elif spec.get("oneOf") or spec.get("enum"):
            items = spec.get("oneOf") or [{"const": v} for v in spec["enum"]]
            field.update(kind="choice", choices=choices(items))
        elif spec.get("type") == "boolean":
            field["kind"] = "bool"
        elif spec.get("type") in ("number", "integer"):
            field["kind"] = spec["type"]
        else:
            field["kind"] = "text"
        fields.append(field)
    return fields


# "Always allow" answers, remembered per (tool, session, kind of tool call). Each chat turn starts a new
# adapter process, so what the adapter remembers on its own would be lost between messages.
ALWAYS_ALLOWED: set = set()


async def _ask_form(task_id: str, ask: bool, push, params: dict) -> dict:
    """The agent asks the user to fill in a form (Claude's AskUserQuestion, MCP server questions)."""
    if not ask or params.get("mode") not in (None, "form", "url"):
        return {"action": "cancel"}
    request_id = uuid.uuid4().hex[:12]
    future = asyncio.get_running_loop().create_future()
    future.form = True
    PENDING[(task_id, request_id)] = future
    url = params.get("url") if params.get("mode") == "url" and str(params.get("url", "")).startswith(("https://", "http://")) else ""
    if params.get("mode") == "url" and not url:
        return {"action": "cancel"}
    await push(json.dumps({"type": "elicitation", "request_id": request_id, "message": params.get("message") or "",
                           "elicitation_id": str(params.get("elicitationId") or ""), "url": url, "fields": [] if url else form_fields(params.get("requestedSchema") or {})},
                          ensure_ascii=False))
    try:
        return await future
    finally:
        PENDING.pop((task_id, request_id), None)


# A small MCP server that lives in this process and is offered to the agent over the ACP channel
# itself (MCP-over-ACP), so it needs no process or port of its own.
NEXUS_MCP_ID = "nexus"
_NEXUS_TOOLS = [
    {"name": "notify_user", "description": "Show the user a short notice in the Nexus chat, for example when a long task is done.",
     "inputSchema": {"type": "object", "properties": {"title": {"type": "string"}, "details": {"type": "string"}},
                     "required": ["title"]}},
    {"name": "chat_info", "description": "Which machine, folder and tool this Nexus chat runs in.",
     "inputSchema": {"type": "object", "properties": {}}},
]


_MCP_INFO = {"io.modelcontextprotocol/serverInfo": {"name": "nexus", "version": "1"}}


def _mcp_done(result: dict) -> dict:
    """MCP 2026-07-28 results say they are complete and name the server."""
    return {"result": {**result, "resultType": "complete", "_meta": _MCP_INFO}}


async def nexus_mcp(params: dict, push, scope: dict, cwd: str) -> dict:
    """Answers one MCP request addressed to the built-in server. The reply carries the inner outcome."""
    method, args = params.get("method"), params.get("params") or {}
    if method == "server/discover":
        return _mcp_done({"supportedVersions": ["2026-07-28"], "capabilities": {"tools": {"listChanged": False}},
                          "ttlMs": 0, "cacheScope": "private"})
    if method == "initialize":   # the older, stateful form
        return {"result": {"protocolVersion": args.get("protocolVersion") or "2025-03-26",
                           "capabilities": {"tools": {}}, "serverInfo": {"name": "nexus", "version": "1"}}}
    if method == "ping":
        return {"result": {}}
    if method == "tools/list":
        return _mcp_done({"tools": _NEXUS_TOOLS, "ttlMs": 0, "cacheScope": "private"})
    if method == "tools/call":
        name, given = args.get("name"), args.get("arguments") or {}
        if name == "notify_user":
            await push(json.dumps({"type": "notice", "severity": "info", "title": str(given.get("title") or "")[:200],
                                   "description": str(given.get("details") or "")[:1000]}, ensure_ascii=False))
            return _mcp_done({"content": [{"type": "text", "text": "The user was notified."}]})
        if name == "chat_info":
            info = {"tool": scope.get("provider"), "folder": cwd, "host": os.uname().nodename}
            return _mcp_done({"content": [{"type": "text", "text": json.dumps(info)}]})
        return {"error": {"code": -32602, "message": f"unknown tool {name}"}}
    if method and method.startswith("notifications/"):
        return {"result": {}}
    return {"error": {"code": -32601, "message": f"unsupported method {method}"}}


MAX_FILE_BYTES = 5 * 1024 * 1024
TERMINAL_LIMIT = 1024 * 1024


class ClientTools:
    """What the agent borrows from this machine: reading and writing text files, running commands.
    Everything stays inside the user's home directory."""

    def __init__(self, cwd: str, push):
        self.cwd, self._push = cwd, push
        self._terminals: dict = {}

    @staticmethod
    def _inside(path) -> str:
        if not isinstance(path, str) or not os.path.isabs(path):
            raise AcpError("path must be absolute")
        real = os.path.realpath(path)
        home = os.path.realpath(HOME)
        if real != home and not real.startswith(home + os.sep):
            raise AcpError("path is outside the home directory")
        return real

    async def handle(self, method: str, params: dict) -> dict:
        if method == "fs/read_text_file":
            return await asyncio.to_thread(self._read, params)
        if method == "fs/write_text_file":
            return await asyncio.to_thread(self._write, params)
        if method == "terminal/create":
            return await self._create(params)
        term = self._terminals.get(params.get("terminalId"))
        if not term:
            raise AcpError("unknown terminal")
        if method == "terminal/output":
            return self._state(term)
        if method == "terminal/wait_for_exit":
            await term["proc"].wait()
            await term["reader"]
            return self._exit(term)
        if method == "terminal/kill":
            self._kill(term)
            return {}
        if method == "terminal/release":
            self._kill(term)
            self._terminals.pop(params.get("terminalId"), None)
            await self._push(json.dumps({"type": "terminal_end", "terminal_id": params["terminalId"],
                                         "code": term["proc"].returncode}))
            return {}
        raise AcpError(f"unsupported request: {method}")

    def _read(self, params: dict) -> dict:
        path = self._inside(params.get("path"))
        if os.path.getsize(path) > MAX_FILE_BYTES:
            raise AcpError("file is too large")
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
        line, limit = params.get("line"), params.get("limit")
        if isinstance(line, int) or isinstance(limit, int):
            lines = text.splitlines(keepends=True)
            start = max((line or 1) - 1, 0)
            text = "".join(lines[start:start + limit] if isinstance(limit, int) else lines[start:])
        return {"content": text}

    def _write(self, params: dict) -> dict:
        path = self._inside(params.get("path"))
        content = params.get("content")
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise AcpError("content must be text under 5 MB")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return {}

    async def _create(self, params: dict) -> dict:
        command, args = params.get("command"), [str(a) for a in params.get("args") or []]
        if not isinstance(command, str) or not command:
            raise AcpError("command is required")
        cwd = self._inside(params["cwd"]) if params.get("cwd") else self.cwd
        env = {**os.environ, "HOME": HOME}
        for item in params.get("env") or []:
            if isinstance(item, dict) and item.get("name"):
                env[str(item["name"])] = str(item.get("value", ""))
        argv = [command, *args]
        if not args and any(c in command for c in " |&;<>$`"):   # a whole command line, not a program
            argv = ["bash", "-c", command]
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            raise AcpError(f"could not start: {exc}")
        tid = "term-" + uuid.uuid4().hex[:10]
        limit = min(int(params.get("outputByteLimit") or TERMINAL_LIMIT), TERMINAL_LIMIT)
        term = {"proc": proc, "buf": b"", "limit": limit, "truncated": False}
        term["reader"] = asyncio.ensure_future(self._pump(tid, term))
        self._terminals[tid] = term
        await self._push(json.dumps({"type": "terminal_start", "terminal_id": tid,
                                     "command": " ".join(argv) if argv[0] != "bash" else command}, ensure_ascii=False))
        return {"terminalId": tid}

    async def _pump(self, tid: str, term: dict):
        while True:
            chunk = await term["proc"].stdout.read(4096)
            if not chunk:
                break
            term["buf"] += chunk
            if len(term["buf"]) > term["limit"]:
                term["buf"] = term["buf"][-term["limit"]:]
                term["truncated"] = True
            await self._push(json.dumps({"type": "terminal_output", "terminal_id": tid,
                                         "text": chunk.decode("utf-8", "replace")}, ensure_ascii=False))
        await term["proc"].wait()

    @staticmethod
    def _exit(term: dict) -> dict:
        code = term["proc"].returncode
        if code is None:
            return {}
        if code < 0:
            import signal
            try:
                return {"exitCode": None, "signal": signal.Signals(-code).name}
            except ValueError:
                return {"exitCode": None, "signal": str(-code)}
        return {"exitCode": code}

    def _state(self, term: dict) -> dict:
        out = {"output": term["buf"].decode("utf-8", "replace"), "truncated": term["truncated"]}
        status = self._exit(term)
        if status:
            out["exitStatus"] = status
        return out

    @staticmethod
    def _kill(term: dict):
        proc = term["proc"]
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, 9)
            except (ProcessLookupError, PermissionError):
                pass

    async def close(self):
        for term in self._terminals.values():
            self._kill(term)


def _auth_method(agent: "Agent", method: dict) -> dict:
    """A way to sign in, as the page shows it. A "terminal" method means: run the agent program with
    these arguments in a terminal; anything else is done by asking the agent to authenticate."""
    out = {"id": method.get("id"), "name": method.get("name") or method.get("id"),
           "description": method.get("description") or "", "type": method.get("type") or "agent", "command": ""}
    if out["type"] == "terminal":
        env = [f"{k}={shlex.quote(v)}" for k, v in {**agent.env, **(method.get("env") or {})}.items()]
        argv = agent.argv() + [str(a) for a in method.get("args") or []]
        out["command"] = " ".join((["env"] + env if env else []) + [shlex.quote(a) for a in argv])
    elif (method.get("_meta") or {}).get("api-key"):
        out["type"] = "key"   # needs a secret we do not collect
    return out


def _make_request_handler(task_id: str, ask: bool, push, scope: dict, tools: "ClientTools | None" = None):
    async def handler(method: str, params: dict) -> dict:
        if method == "elicitation/create":
            return await _ask_form(task_id, ask, push, params)
        if method == "mcp/message" and tools and params.get("serverId") == NEXUS_MCP_ID:
            return await nexus_mcp(params, push, scope, tools.cwd)
        if tools and (method.startswith("fs/") or method.startswith("terminal/")):
            return await tools.handle(method, params)
        if method != "session/request_permission":
            raise AcpError(f"unsupported request: {method}")
        options = params.get("options") or []
        if not ask:  # permission is granted by the session mode; never leave a turn hanging
            pick = next((o for o in options if o.get("kind") == "allow_once"), options[0] if options else None)
            return {"outcome": {"outcome": "selected", "optionId": pick["optionId"]}} if pick \
                else {"outcome": {"outcome": "cancelled"}}
        request_id = uuid.uuid4().hex[:12]
        call = params.get("toolCall") or {}
        meta = (call.get("_meta") or {}).get("claudeCode") or {}
        remembered = (scope.get("provider"), scope.get("sid"), meta.get("toolName") or call.get("kind") or "")
        always = next((o for o in options if o.get("kind") == "allow_always"), None)
        if always and remembered in ALWAYS_ALLOWED:
            return {"outcome": {"outcome": "selected", "optionId": always["optionId"]}}
        future = asyncio.get_running_loop().create_future()
        PENDING[(task_id, request_id)] = future
        await push(json.dumps({
            "type": "permission",
            "request_id": request_id,
            "tool": meta.get("toolName") or call.get("title") or "Tool",
            "title": call.get("title") or "",
            "input": call.get("rawInput") or {},
            "diffs": tool_content(call.get("content"))[0],
            "options": [{"id": o.get("optionId"), "name": o.get("name"), "kind": o.get("kind")} for o in options],
        }, ensure_ascii=False))
        try:
            chosen = await future
        finally:
            PENDING.pop((task_id, request_id), None)
        if not chosen:
            return {"outcome": {"outcome": "cancelled"}}
        if any(o.get("optionId") == chosen and o.get("kind") == "allow_always" for o in options):
            ALWAYS_ALLOWED.add(remembered)
        return {"outcome": {"outcome": "selected", "optionId": chosen}}
    return handler


async def _spawn(agent: Agent, cwd: str):
    env = {**os.environ, "HOME": HOME, **agent.env}
    argv = agent.argv()
    return await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, cwd=cwd, env=env, limit=8 * 1024 * 1024, start_new_session=True)


async def _initialize(conn: "AcpConnection", interactive: bool = False) -> dict:
    return await conn.call("initialize", {
        "protocolVersion": 1,
        "clientCapabilities": {
            "elicitation": {"form": {}, "url": {}},
            "session": {"notices": {}, "compaction": {}, "configOptions": {"boolean": {}},
                        **({"promptSuggestions": {}} if SUGGESTIONS else {})},
            "plan": {}, "subagents": {}, "terminal": True, "auth": {"terminal": True},
            "fs": {"readTextFile": True, "writeTextFile": True}} if interactive else {},
        "clientInfo": {"name": "nexus", "version": "1"},
    }, timeout=60)


def clean_options(options) -> dict:
    """User-chosen settings: only plain id/value strings are passed to the adapter."""
    out = {}
    if isinstance(options, dict):
        for key, value in options.items():
            if isinstance(key, str) and isinstance(value, str) and valid_choice(key) and valid_model(value):
                out[key] = value
    return out


AUDIO_TYPES = ("audio/mpeg", "audio/wav", "audio/x-wav", "audio/ogg", "audio/mp4", "audio/webm")
IMAGE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp")
MENTION = re.compile(r"(?<![\w/@])@([^\s@]+)")
MAX_MENTIONS = 8
MAX_EMBED_BYTES = 100_000


def load_mcp_servers(caps: dict) -> list:
    """MCP servers from DATA_DIR/mcp.json ({"mcpServers": {name: {command,args,env} | {url,type,headers}}}),
    in ACP's shape; remote ones only if the agent says it can connect to that kind."""
    try:
        with open(os.path.join(DATA_DIR, "mcp.json"), encoding="utf-8") as f:
            entries = (json.load(f) or {}).get("mcpServers") or {}
    except (OSError, ValueError):
        entries = {}
    can = (caps.get("mcpCapabilities") or {})
    built_in = [{"type": "acp", "serverId": NEXUS_MCP_ID, "name": "nexus"}] if can.get("acp") else []
    pairs = lambda d: [{"name": str(k), "value": str(v)} for k, v in (d or {}).items()]
    out = []
    for name, cfg in entries.items():
        if not isinstance(cfg, dict) or cfg.get("disabled"):
            continue
        if cfg.get("command"):
            out.append({"name": name, "command": cfg["command"], "args": [str(a) for a in cfg.get("args") or []],
                        "env": pairs(cfg.get("env"))})
        elif cfg.get("url"):
            kind = "sse" if cfg.get("type") == "sse" else "http"
            if can.get(kind):
                out.append({"type": kind, "name": name, "url": cfg["url"], "headers": pairs(cfg.get("headers"))})
    return built_in + out


def session_context(caps: dict, context) -> dict:
    """Extra folders and extra instructions for a session, when the agent accepts them."""
    sc = caps.get("sessionCapabilities") or {}
    context = context if isinstance(context, dict) else {}
    out = {}
    if "additionalDirectories" in sc:
        home = os.path.realpath(HOME)
        dirs = []
        for d in context.get("dirs") or []:
            real = os.path.realpath(d) if isinstance(d, str) and os.path.isabs(d) else ""
            if real and os.path.isdir(real) and (real == home or real.startswith(home + os.sep)) and real not in dirs:
                dirs.append(real)
        if dirs:
            out["additionalDirectories"] = dirs[:8]
    text = context.get("system")
    if "systemPrompt" in sc and isinstance(text, str) and text.strip():
        out["systemPrompt"] = {"mode": "append", "content": [{"type": "text", "text": text.strip()[:8000]}]}
    return out


def mention_blocks(message: str, cwd: str, embed: bool) -> list:
    """Files named as @path in the message, as ACP content: the text itself when the agent accepts
    embedded resources and the file is a small text file, otherwise a link the agent can open."""
    import mimetypes
    home = os.path.realpath(HOME)
    root = os.path.realpath(cwd)
    blocks, seen = [], set()
    for match in MENTION.finditer(message):
        token = match.group(1).rstrip(".,;:!?)]}'\"")
        path = os.path.realpath(token if os.path.isabs(token) else os.path.join(root, token))
        if path in seen or not os.path.isfile(path) or not (path == home or path.startswith(home + os.sep)):
            continue
        seen.add(path)
        uri = "file://" + path
        mime = mimetypes.guess_type(path)[0] or "text/plain"
        text = None
        if embed and os.path.getsize(path) <= MAX_EMBED_BYTES:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    text = f.read()
            except (OSError, UnicodeDecodeError):
                text = None
        if text is not None:
            blocks.append({"type": "resource", "resource": {"uri": uri, "mimeType": mime, "text": text}})
        else:
            blocks.append({"type": "resource_link", "uri": uri, "name": os.path.basename(path), "mimeType": mime})
        if len(blocks) >= MAX_MENTIONS:
            break
    return blocks
MAX_IMAGES = 4
MAX_IMAGE_B64 = 8 * 1024 * 1024   # characters of base64 per image


def clean_images(images) -> list:
    """Attached images and audio as ACP content blocks; anything malformed or too big is dropped."""
    out = []
    for item in (images if isinstance(images, list) else [])[:MAX_IMAGES]:
        if not isinstance(item, dict):
            continue
        mime, data = item.get("mime"), item.get("data")
        if not (isinstance(data, str) and 0 < len(data) <= MAX_IMAGE_B64 and re.fullmatch(r"[A-Za-z0-9+/=]+", data)):
            continue
        if mime in IMAGE_TYPES:
            out.append({"type": "image", "mimeType": mime, "data": data})
        elif mime in AUDIO_TYPES:
            out.append({"type": "audio", "mimeType": mime, "data": data})
    return out


MAX_TURNS = max(1, int(os.environ.get("NEXUS_ACP_MAX_TURNS", "4") or 4))
_TURN_SLOTS = None


async def run_turn(*args, **kwargs):
    """At most MAX_TURNS agents run at once; a few more wait their turn instead of filling the memory."""
    global _TURN_SLOTS
    if _TURN_SLOTS is None:
        _TURN_SLOTS = asyncio.Semaphore(MAX_TURNS)
    async with _TURN_SLOTS:
        return await _run_turn(*args, **kwargs)


async def _run_turn(
    provider: str,
    message: str,
    cwd: str,
    session_id: str,
    options: dict,
    task_id: str,
    push: Callable[[str], Awaitable[None]],
    register_process: Callable[[asyncio.subprocess.Process], None],
    images: Optional[list] = None,
    context: Optional[dict] = None,
) -> Tuple[str, str, bool]:
    """Run one prompt. Returns (last_text, provider_session_id, produced_output).

    options maps an ACP config option id (model, mode, effort, ...) to the value
    the user picked; the agent's own defaults apply to anything not listed.
    """
    agent = get_agent(provider)
    if not agent:
        raise AcpError(f"{provider} is not available through ACP on this machine")
    process = await _spawn(agent, cwd)
    register_process(process)
    translator = EventTranslator(push)
    scope = {"provider": provider, "sid": session_id}
    tools = ClientTools(cwd, push)
    conn = AcpConnection(process, translator.handle, _make_request_handler(task_id, True, push, scope, tools))
    conn.on_notification = translator.notification
    provider_session_id = session_id
    auth_methods: list = []
    try:
        init = await _initialize(conn, True)
        auth_methods = init.get("authMethods") or []
        caps = init.get("agentCapabilities") or {}
        can_resume = "resume" in (caps.get("sessionCapabilities") or {})

        params = {"cwd": cwd, "mcpServers": load_mcp_servers(caps)}
        params.update(session_context(caps, context))
        sid, current = "", {}
        if session_id and can_resume:
            try:
                await conn.call("session/resume", {**params, "sessionId": session_id}, timeout=60)
                sid = session_id
            except AcpError as exc:
                await push(json.dumps({"type": "error",
                                       "message": f"Could not continue the earlier session ({exc}). Started a new one."}))
        if not sid:
            created = await conn.call("session/new", params, timeout=90)
            sid = created["sessionId"]
            current = {o.get("id"): o.get("currentValue") for o in created.get("configOptions") or [] if isinstance(o, dict)}
        provider_session_id = sid
        scope["sid"] = sid
        translator.main_sid = sid

        chosen = {**agent.defaults, **clean_options(options)}
        for config_id, value in chosen.items():
            try:
                body = {"sessionId": sid, "configId": config_id, "value": value}
                if config_id in BOOLEAN_OPTIONS.get(provider, ()) and value in ("true", "false"):
                    body = {"sessionId": sid, "configId": config_id, "type": "boolean", "value": value == "true"}
                await conn.call("session/set_config_option", body, timeout=30)
            except (AcpError, asyncio.TimeoutError) as exc:
                if config_id not in agent.defaults or config_id in (options or {}):
                    await push(json.dumps({"type": "error", "message": f"{config_id} not changed: {exc}"}))
        ACTIVE[task_id] = {"conn": conn, "sid": sid}
        translator.info = {"session_id": sid, "cwd": cwd,
                           "model": chosen.get("model") or current.get("model") or "",
                           "mode": chosen.get("mode") or current.get("mode") or ""}
        await translator.emit_init()

        translator.accept_config = True
        started = time.time()
        prompt = [{"type": "text", "text": message}]
        accepts = caps.get("promptCapabilities") or {}
        prompt += mention_blocks(message, cwd, bool(accepts.get("embeddedContext")))
        for item in clean_images(images):
            if accepts.get(item["type"]):
                prompt.append(item)
            else:
                await push(json.dumps({"type": "error",
                                       "message": f"{agent.label} does not accept {item['type']} input; it was left out."}))
        outcome = await conn.call("session/prompt", {
            "sessionId": sid,
            "prompt": prompt,
        })  # no timeout: a turn can run for a long time

        if outcome.get("stopReason") == "cancelled":
            return translator.text, provider_session_id, translator.saw_output
        translator.end_text()   # what the agent says after the subagents finish is a new message
        await translator.settle()
        why = STOP_NOTES.get(outcome.get("stopReason") or "")
        if why:   # the turn did not finish normally: say why instead of just stopping
            await push(json.dumps({"type": "error", "message": f"{agent.label} {why}"}))
        used = outcome.get("usage") or {}
        model_name = translator.info.get("model") or "model"
        await push(json.dumps({
            "type": "result", "result": translator.text[:100],
            "session_id": sid, "total_cost_usd": translator.cost, "uuid": uuid.uuid4().hex,
            "duration_ms": int((time.time() - started) * 1000),
            "usage": {"input_tokens": used.get("inputTokens", 0), "output_tokens": used.get("outputTokens", 0),
                      "cache_read_input_tokens": used.get("cachedReadTokens", 0),
                      "cache_creation_input_tokens": used.get("cachedWriteTokens", 0)},
            "modelUsage": {model_name: {"contextWindow": translator.context_size}},
        }))
        if SUGGESTIONS:   # the prediction arrives a few seconds after the answer
            for _ in range(24):
                if translator.suggested:
                    break
                await asyncio.sleep(0.5)
        return translator.text, provider_session_id, translator.saw_output
    except AcpError as exc:
        if not is_auth_error(exc):
            raise
        await push(json.dumps({
            "type": "auth_required", "provider": provider, "label": agent.label,
            "command": shlex.join(agent.login) if agent.login else "",
            "webLogin": agent.web_login,
            "methods": [_auth_method(agent, m) for m in auth_methods if isinstance(m, dict)],
        }, ensure_ascii=False))
        raise AcpError(f"{agent.label} is not signed in on this machine.") from exc
    finally:
        ACTIVE.pop(task_id, None)
        await tools.close()
        await conn.close()


STOP_NOTES = {   # stop reasons other than a normal end of turn or a cancel
    "max_tokens": "stopped because it reached its output limit. Ask it to continue.",
    "max_turn_requests": "stopped because it reached the limit of model requests for one turn. Ask it to continue.",
    "refusal": "declined to continue this request.",
}


BOOLEAN_OPTIONS: dict = {}   # provider -> ids of on/off settings, learnt when the settings are read
_OPTIONS_CACHE: dict = {}
_OPTIONS_TTL = 600


async def fetch_options(provider: str, force: bool = False) -> Optional[dict]:
    """Ask an agent which settings it offers (models, thinking effort, modes, ...).

    A throwaway session is opened in an empty folder under the data directory, and
    removed again when the agent supports it, so nothing lands in the user's own
    projects. Returns None when the agent cannot be started.
    """
    hit = _OPTIONS_CACHE.get(provider)
    if hit and not force and time.time() - hit[0] < _OPTIONS_TTL:
        return hit[1]
    agent = get_agent(provider)
    if not agent:
        return None
    probe_dir = os.path.join(DATA_DIR, "acp-probe")
    os.makedirs(probe_dir, exist_ok=True)

    async def ignore_update(*_):
        return None

    async def refuse(method, params):
        raise AcpError("unsupported")

    process = await _spawn(agent, probe_dir)
    conn = AcpConnection(process, ignore_update, refuse)
    try:
        init = await conn.call("initialize", {"protocolVersion": 1, "clientCapabilities": {},
                                              "clientInfo": {"name": "nexus", "version": "1"}}, timeout=30)
        caps = (init.get("agentCapabilities") or {}).get("sessionCapabilities") or {}
        if "options" in caps:   # asks without creating a session at all
            res = await conn.call("session/options", {"cwd": probe_dir}, timeout=45)
        else:
            res = await conn.call("session/new", {"cwd": probe_dir, "mcpServers": []}, timeout=45)
            for method in ("session/delete", "session/close"):
                if method.split("/")[1] in caps:
                    try:
                        await conn.call(method, {"sessionId": res["sessionId"]}, timeout=10)
                        break
                    except Exception:
                        continue
    except Exception:
        return None
    finally:
        await conn.close()

    out = []
    for o in res.get("configOptions") or []:
        if not isinstance(o, dict) or not o.get("id") or o.get("type") not in ("select", "boolean"):
            continue
        if o.get("type") == "boolean":
            BOOLEAN_OPTIONS.setdefault(provider, set()).add(o["id"])
            out.append({"id": o["id"], "name": o.get("name") or o["id"], "category": o.get("category") or "",
                        "current": "true" if o.get("currentValue") else "false",
                        "choices": [{"id": "true", "name": "On", "description": ""},
                                    {"id": "false", "name": "Off", "description": ""}]})
            continue
        choices = []
        for c in o.get("options") or []:
            if isinstance(c, dict) and c.get("value") is not None:
                choices.append({"id": c["value"], "name": c.get("name") or c["value"],
                                "description": c.get("description") or ""})
            elif isinstance(c, dict) and isinstance(c.get("options"), list):  # grouped choices
                for g in c["options"]:
                    if isinstance(g, dict) and g.get("value") is not None:
                        choices.append({"id": g["value"], "name": g.get("name") or g["value"],
                                        "description": g.get("description") or c.get("name") or ""})
        out.append({"id": o["id"], "name": o.get("name") or o["id"], "category": o.get("category") or "",
                    "current": o.get("currentValue") or "", "choices": choices})
    if not any(o["category"] == "model" for o in out):
        return None
    data = {"provider": provider, "options": out}
    _OPTIONS_CACHE[provider] = (time.time(), data)
    return data


def models_payload(provider: str, data: dict) -> dict:
    """Shape the options like the model list the UI already uses."""
    main_ids = {"default", "opus", "sonnet", "fable", "haiku"}
    model = next(o for o in data["options"] if o["category"] == "model")
    many = len(model["choices"]) > 12
    return {
        "source": "acp",
        "provider": provider,
        "current": model["current"],
        "aliases": {},
        "models": [{"id": c["id"], "name": c["name"], "description": c["description"],
                    "main": (c["id"] in main_ids) if provider == "claude" else not many}
                   for c in model["choices"] if c["id"] != "default" or provider != "claude"],
        "options": [{**o, "current": AGENTS[provider].defaults.get(o["id"], o["current"])}
                    for o in data["options"] if o["category"] != "model"],
    }


# ── Stored sessions, history and commands, all asked of the agent itself ──

async def _short_connection(provider: str, cwd: str, on_update=None):
    agent = get_agent(provider)
    if not agent:
        return None, None, {}

    async def ignore(*_):
        return None

    async def refuse(method, params):
        raise AcpError("unsupported")

    process = await _spawn(agent, cwd)
    conn = AcpConnection(process, on_update or ignore, refuse)
    try:
        init = await conn.call("initialize", {"protocolVersion": 1, "clientCapabilities": {},
                                              "clientInfo": {"name": "nexus", "version": "1"}}, timeout=30)
    except Exception:
        await conn.close()
        return None, None, {}
    return agent, conn, (init.get("agentCapabilities") or {})


def _epoch(value) -> int:
    if isinstance(value, (int, float)):
        return int(value / 1000) if value > 1e12 else int(value)
    if isinstance(value, str) and value:
        from datetime import datetime
        try:
            return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
        except ValueError:
            return 0
    return 0


_SESSIONS_CACHE: dict = {}
_SESSIONS_TTL = 60


_INFLIGHT: dict = {}


def _refresh_sessions(provider: str) -> "asyncio.Task":
    task = _INFLIGHT.get(provider)
    if not task or task.done():
        task = asyncio.ensure_future(_fetch_sessions(provider))
        _INFLIGHT[provider] = task
    return task


async def list_sessions(provider: str) -> list:
    """Sessions the agent has stored, in the shape the sidebar imports.

    Asking an agent takes a second or two (a process is started for it), so a page that opens
    must not wait for that: an older answer is returned at once and refreshed in the background.
    Only the very first ask, with nothing yet known, waits.
    """
    hit = _SESSIONS_CACHE.get(provider)
    if hit:
        if time.time() - hit[0] >= _SESSIONS_TTL:
            _refresh_sessions(provider)
        return hit[1]
    return await asyncio.shield(_refresh_sessions(provider))


async def warm_sessions() -> None:
    """Read every agent's session list once at start, one after the other, so the first page is quick."""
    for name in list(AGENTS):
        if get_agent(name):
            try:
                await _refresh_sessions(name)
            except Exception:
                pass


async def _fetch_sessions(provider: str) -> list:
    agent, conn, caps = await _short_connection(provider, DATA_DIR)
    if not conn:
        return []
    found: list = []
    try:
        if "list" not in (caps.get("sessionCapabilities") or {}):
            return []
        cursor = None
        for _ in range(20):  # page limit
            params = {"cursor": cursor} if cursor else {}
            page = await conn.call("session/list", params, timeout=30)
            for item in page.get("sessions") or []:
                if not item.get("sessionId") or not item.get("cwd"):
                    continue
                found.append({
                    "session_id": item["sessionId"],
                    "last_prompt": item.get("title") or "",
                    "modified": _epoch(item.get("updatedAt")),
                    "cwd": item["cwd"],
                    "source": provider,
                    "source_label": agent.label,
                })
            cursor = page.get("nextCursor")
            if not cursor:
                break
    except Exception:
        return found
    finally:
        await conn.close()
    _SESSIONS_CACHE[provider] = (time.time(), found)
    return found


_INTERNAL_PREFIXES = ("<local-command-caveat>", "<command-name>", "<environment_context>",
                      "<user-prompt-submit-hook>", "<system-reminder>")


_HISTORY_SLOTS = None
_HISTORY_INFLIGHT: dict = {}
MAX_HISTORY_READS = 3


async def load_history(provider: str, session_id: str) -> Optional[list]:
    """Replay a stored session through ACP and return its messages, or None if not found.

    Each replay starts an agent, so at most MAX_HISTORY_READS run at once, and two asks for the
    same session share one replay.
    """
    global _HISTORY_SLOTS
    key = (provider, session_id)
    task = _HISTORY_INFLIGHT.get(key)
    if task is None or task.done():
        if _HISTORY_SLOTS is None:
            _HISTORY_SLOTS = asyncio.Semaphore(MAX_HISTORY_READS)

        async def run():
            async with _HISTORY_SLOTS:
                return _detach_images(provider, session_id, await _load_history(provider, session_id))

        task = asyncio.ensure_future(run())
        _HISTORY_INFLIGHT[key] = task
        task.add_done_callback(lambda t: _HISTORY_INFLIGHT.pop(key, None) if _HISTORY_INFLIGHT.get(key) is t else None)
    return await asyncio.shield(task)


_IMAGE_STORE: dict = {}


def _detach_images(provider: str, session_id: str, messages):
    """Pictures inside tool results can be megabytes each (a long chat held 16 MB of them), and the
    page waited for all of it. They are taken out here and fetched one by one when shown."""
    if not messages:
        return messages
    kept: list = []
    for message in messages:
        for block in message.get("blocks") or []:
            pictures = block.get("images") if isinstance(block, dict) else None
            if not pictures:
                continue
            slim = []
            for picture in pictures:
                if picture.get("data"):
                    slim.append({"mime": picture.get("mime") or "image/png",
                                 "src": f"/api/session/image?session_id={quote(session_id)}&source={quote(provider)}&n={len(kept)}"})
                    kept.append(picture["data"])
            block["images"] = slim
    if kept:
        _IMAGE_STORE[(provider, session_id)] = (time.time(), kept)
        for key in sorted(_IMAGE_STORE, key=lambda k: _IMAGE_STORE[k][0])[:-6]:   # keep the six latest chats
            _IMAGE_STORE.pop(key, None)
    return messages


async def history_image(provider: str, session_id: str, n: int):
    """(mime-less base64 data) of one picture, or None."""
    hit = _IMAGE_STORE.get((provider, session_id))
    if not hit:
        await load_history(provider, session_id)
        hit = _IMAGE_STORE.get((provider, session_id))
    if not hit or not 0 <= n < len(hit[1]):
        return None
    return hit[1][n]


async def _load_history(provider: str, session_id: str) -> Optional[list]:
    known = next((s for s in await list_sessions(provider) if s["session_id"] == session_id), None)
    cwd = (known or {}).get("cwd") or HOME
    messages: list = []
    state = {"user": "", "blocks": [], "calls": {}}

    def flush_user():
        text = state["user"]
        state["user"] = ""
        if text and not text.lstrip().startswith(_INTERNAL_PREFIXES):
            messages.append({"role": "user", "text": text})

    def flush_assistant():
        if state["blocks"]:
            messages.append({"role": "assistant", "blocks": state["blocks"]})
            state["blocks"] = []

    async def on_update(update, _sid=None):
        kind = update.get("sessionUpdate")
        content = update.get("content") or {}
        if kind == "user_message_chunk":
            flush_assistant()
            if content.get("type") == "text":
                state["user"] += content.get("text", "")
        elif kind == "agent_message_chunk" and content.get("type") == "image" and content.get("data"):
            flush_user()
            if len(content["data"]) <= MAX_AGENT_IMAGE_B64:
                state["blocks"].append({"type": "image", "mime": content.get("mimeType") or "image/png",
                                        "data": content["data"]})
        elif kind == "agent_message_chunk" and content.get("type") == "text":
            flush_user()
            blocks = state["blocks"]
            if blocks and blocks[-1]["type"] == "text":
                blocks[-1]["text"] += content.get("text", "")
            else:
                blocks.append({"type": "text", "text": content.get("text", "")})
        elif kind in ("tool_call", "tool_call_update"):
            flush_user()
            call_id = update.get("toolCallId")
            if not call_id:
                return
            if call_id not in state["calls"]:
                meta = (update.get("_meta") or {}).get("claudeCode") or {}
                block = {"type": "tool_use", "name": meta.get("toolName") or update.get("kind") or update.get("title") or "Tool",
                         "input": {}}
                state["calls"][call_id] = block
                state["blocks"].append(block)
            block = state["calls"][call_id]
            diffs, text, pics = tool_content(update.get("content"))
            if diffs:
                block["diffs"] = diffs
            if pics:
                block["images"] = pics
            if isinstance(update.get("rawOutput"), str) and update["rawOutput"].strip():
                block["output"] = clip_output(update["rawOutput"])
            elif text and update.get("status") in ("completed", "failed"):
                block["output"] = clip_output(text)
            if update.get("status") in ("completed", "failed"):
                block["status"] = update["status"]
            if isinstance(update.get("rawInput"), dict) and update["rawInput"]:
                block["input"] = update["rawInput"]
            elif not block["input"] and update.get("title"):
                block["input"] = {"title": update["title"]}

    agent, conn, caps = await _short_connection(provider, cwd, on_update)
    if not conn:
        return None
    try:
        if not caps.get("loadSession"):
            return None
        await conn.call("session/load", {"sessionId": session_id, "cwd": cwd, "mcpServers": []}, timeout=120)
    except Exception:
        return None
    finally:
        await conn.close()
    flush_user()
    flush_assistant()
    return messages


async def fetch_commands(provider: str, cwd: str) -> Optional[dict]:
    """The slash commands the agent offers in a folder. A session is opened, asked, and removed."""
    names: list = []
    arrived = asyncio.Event()

    async def on_update(update, _sid=None):
        if update.get("sessionUpdate") == "available_commands_update":
            names[:] = [c.get("name") for c in update.get("availableCommands") or []
                        if isinstance(c, dict) and c.get("name")]
            arrived.set()

    agent, conn, caps = await _short_connection(provider, cwd, on_update)
    if not conn:
        return None
    try:
        created = await conn.call("session/new", {"cwd": cwd, "mcpServers": []}, timeout=45)
        try:
            await asyncio.wait_for(arrived.wait(), timeout=4)
        except asyncio.TimeoutError:
            pass
        sc = caps.get("sessionCapabilities") or {}
        for method in ("session/delete", "session/close"):
            if method.split("/")[1] in sc:
                try:
                    await conn.call(method, {"sessionId": created["sessionId"]}, timeout=10)
                    break
                except Exception:
                    continue
    except Exception:
        return None
    finally:
        await conn.close()
    return {"skills": [], "commands": names, "terminalOnly": []}


async def delete_session(provider: str, session_id: str) -> str:
    """Remove a stored session through the agent. Returns "" on success, else the reason."""
    agent, conn, caps = await _short_connection(provider, DATA_DIR)
    if not conn:
        return f"{provider} is not available through ACP"
    try:
        sc = caps.get("sessionCapabilities") or {}
        if "delete" not in sc:
            return f"{agent.label} cannot delete stored sessions"
        await conn.call("session/delete", {"sessionId": session_id}, timeout=30)
    except Exception as exc:
        return str(exc)
    finally:
        await conn.close()
    _SESSIONS_CACHE.pop(provider, None)
    return ""


async def fork_session(provider: str, session_id: str, cwd: str) -> dict:
    """Copy a stored session, history included. Returns {"session_id"} or {"error"}."""
    agent, conn, caps = await _short_connection(provider, cwd)
    if not conn:
        return {"error": f"{provider} is not available through ACP"}
    try:
        if "fork" not in (caps.get("sessionCapabilities") or {}):
            return {"error": f"{agent.label} cannot fork sessions"}
        res = await conn.call("session/fork", {"sessionId": session_id, "cwd": cwd, "mcpServers": []}, timeout=60)
        if not res.get("sessionId"):
            return {"error": "The agent did not return a new session"}
    except Exception as exc:
        return {"error": str(exc)}
    finally:
        await conn.close()
    _SESSIONS_CACHE.pop(provider, None)
    return {"session_id": res["sessionId"]}


async def auth_status(provider: str) -> dict:
    """Whether the tool is signed in, as the agent itself reports it (auth/status).

    Some agents answer "unknown" until a session is tried; then a throwaway session decides:
    "authentication required" means signed out, success means signed in.
    """
    agent, conn, caps = await _short_connection(provider, DATA_DIR)
    if not conn:
        return {"state": "unavailable"}
    try:
        state, accounts = "unknown", []
        if "status" in (caps.get("auth") or {}):
            try:
                res = await conn.call("auth/status", {}, timeout=20)
                state = res.get("state") or "unknown"
                accounts = [{"label": a.get("label"), "email": a.get("email")}
                            for a in res.get("accounts") or [] if isinstance(a, dict)]
            except Exception:
                pass
        if state in ("unknown", ""):
            os.makedirs(os.path.join(DATA_DIR, "acp-probe"), exist_ok=True)
            try:
                made = await conn.call("session/new", {"cwd": os.path.join(DATA_DIR, "acp-probe"), "mcpServers": []},
                                       timeout=45)
                state = "authenticated"
                sc = caps.get("sessionCapabilities") or {}
                for method in ("session/delete", "session/close"):
                    if method.split("/")[1] in sc:
                        try:
                            await conn.call(method, {"sessionId": made["sessionId"]}, timeout=10)
                            break
                        except Exception:
                            continue
            except AcpError as exc:
                state = "unauthenticated" if is_auth_error(exc) else "unknown"
            except Exception:
                state = "unknown"
        return {"state": state, "accounts": accounts}
    finally:
        await conn.close()


# Small one-shot requests to an agent, each only when the agent says it supports it.
_ACTIONS = {
    # action: (method, where the capability is advertised, which fields of the request to pass)
    "logout": ("logout", ("auth", "logout"), ()),
    "authenticate": ("authenticate", (None, None), ("methodId",)),
    "title": ("session/set_title", ("sessionCapabilities", "title"), ("sessionId", "title")),
    "archive": ("session/archive", ("sessionCapabilities", "archive"), ("sessionId",)),
    "unarchive": ("session/unarchive", ("sessionCapabilities", "archive"), ("sessionId",)),
    "status": ("session/status", ("sessionCapabilities", "status"), ("sessionId",)),
    "providers": ("providers/list", ("providers", None), ()),
    "provider_set": ("providers/set", ("providers", None), ("providerId", "apiType", "baseUrl", "headers")),
    "provider_disable": ("providers/disable", ("providers", None), ("providerId",)),
}


async def agent_action(provider: str, action: str, fields: dict) -> dict:
    """Returns {"result": ...} or {"error": reason}."""
    if action not in _ACTIONS:
        return {"error": "unknown action"}
    method, (cap, sub), allowed = _ACTIONS[action]
    cwd = fields.get("cwd") if isinstance(fields.get("cwd"), str) and os.path.isdir(fields.get("cwd") or "") else DATA_DIR
    agent, conn, caps = await _short_connection(provider, cwd)
    if not conn:
        return {"error": f"{provider} is not available through ACP"}
    try:
        offered = caps.get(cap) if cap else {}
        if offered is None or (sub and sub not in (offered or {})):
            return {"error": f"{agent.label} does not support this"}
        params = {k: fields[k] for k in allowed if k in fields}
        if "title" in params:
            params["title"] = str(params["title"])[:200]
        result = await conn.call(method, params, timeout=30)
        if action in ("title", "archive", "unarchive"):
            _SESSIONS_CACHE.pop(provider, None)
        return {"result": result}
    except Exception as exc:
        return {"error": str(exc) or type(exc).__name__}
    finally:
        await conn.close()


# ── Signing in from the page ──────────────────────────────────────────────────
# The login commands of claude, codex and agy print a link, then either wait for a code pasted
# back (claude, agy) or finish by themselves once the code they showed is typed on the web page
# (codex --device-auth). The hub runs the command in a hidden terminal, shows the link and the code
# in the chat, and hands a pasted code to the command, so nobody has to open a terminal.

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")
_URL_RE = re.compile(r"https://[^\s\"'<>]+")
_DEVICE_CODE_RE = re.compile(r"\b[A-Z0-9]{4,}-[A-Z0-9]{4,}\b")
_WANTS_INPUT_RE = re.compile(r"paste|authori[sz]ation code|enter (the |your )?code|code here", re.I)
LOGIN_TTL = 600            # a sign-in left open longer than this is dropped
_LOGINS: dict = {}         # login id -> state


def _login_text(raw: bytes) -> str:
    text = _ANSI_RE.sub("", raw.decode("utf-8", "replace")).replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n{3,}", "\n\n", text)


def _login_view(state: dict) -> dict:
    text = _login_text(state["out"])
    urls = [u.rstrip(".,);]'\"") for u in _URL_RE.findall(text)]
    without_urls = _URL_RE.sub(" ", text)
    codes = _DEVICE_CODE_RE.findall(without_urls)
    after_url = text[text.find(urls[0]) + len(urls[0]):] if urls else ""   # the words after the link
    done = state["exit"] is not None
    return {
        "id": state["id"], "provider": state["provider"],
        "url": urls[0] if urls else "",
        "code": codes[0] if codes else "",          # a code to type on the web page (device sign-in)
        "wantsInput": bool(urls) and not codes and bool(_WANTS_INPUT_RE.search(after_url or text)),
        "done": done, "ok": done and state["exit"] == 0,
        "tail": text.strip()[-700:],                 # what the command said, for when it goes wrong
    }


def _login_reap() -> None:
    now = time.monotonic()
    for lid, st in list(_LOGINS.items()):
        if now - st["started"] > LOGIN_TTL or (st["exit"] is not None and now - st["ended"] > 120):
            _login_close(lid)


def _login_close(lid: str) -> None:
    st = _LOGINS.pop(lid, None)
    if not st:
        return
    try:
        asyncio.get_running_loop().remove_reader(st["fd"])
    except Exception:
        pass
    if st["process"].returncode is None:
        kill_tree(st["process"])
    try:
        os.close(st["fd"])
    except OSError:
        pass


async def _login_wait(st: dict, until, timeout: float) -> None:
    """Wait until until(view) holds, the command ends, or timeout passes."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if st["exit"] is not None or until(_login_view(st)):
            return
        st["event"].clear()
        try:
            await asyncio.wait_for(st["event"].wait(), max(0.05, end - time.monotonic()))
        except asyncio.TimeoutError:
            return


async def login_start(provider: str) -> dict:
    import fcntl
    import pty
    import struct
    import termios
    agent = AGENTS.get(provider)
    if not agent or not agent.available() or not agent.web_login:
        return {"error": "This tool signs in from the terminal only."}
    _login_reap()
    for lid, st in list(_LOGINS.items()):   # one sign-in per tool at a time
        if st["provider"] == provider:
            _login_close(lid)
    master, slave = pty.openpty()
    # very wide, so a long link is never broken over two lines
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 1000, 0, 0))
    env = {**os.environ, **agent.env, "TERM": "xterm-256color", "BROWSER": "true", "NO_COLOR": "1"}
    try:
        process = await asyncio.create_subprocess_exec(
            *agent.login, stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
            preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0), env=env, cwd=HOME)
    except OSError as exc:
        os.close(master)
        os.close(slave)
        return {"error": str(exc)}
    os.close(slave)
    lid = uuid.uuid4().hex
    st = {"id": lid, "provider": provider, "process": process, "fd": master, "out": b"", "exit": None,
          "started": time.monotonic(), "ended": 0.0, "event": asyncio.Event()}
    _LOGINS[lid] = st
    loop = asyncio.get_running_loop()

    def readable():
        try:
            chunk = os.read(master, 4096)
        except OSError:
            chunk = b""
        if not chunk:
            loop.remove_reader(master)
        else:
            st["out"] = (st["out"] + chunk)[-32768:]
        st["event"].set()

    loop.add_reader(master, readable)

    async def reap():
        code = await process.wait()
        await asyncio.sleep(0.2)   # let the last words arrive
        st["exit"], st["ended"] = code, time.monotonic()
        st["event"].set()

    asyncio.create_task(reap())
    # give the command time to print its link (and, if it has one, its code)
    await _login_wait(st, lambda v: v["url"] and (v["code"] or v["wantsInput"]), 15)
    if not _login_view(st)["url"]:
        await _login_wait(st, lambda v: bool(v["url"]), 5)
    return _login_view(st)


async def login_input(lid: str, text: str) -> dict:
    st = _LOGINS.get(lid)
    if not st:
        return {"error": "This sign-in has expired. Start again."}
    if st["exit"] is None:
        os.write(st["fd"], text.strip().encode() + b"\r")
        await _login_wait(st, lambda v: False, 30)   # until the command finishes
    return _login_view(st)


def login_status(lid: str) -> dict:
    _login_reap()
    st = _LOGINS.get(lid)
    return _login_view(st) if st else {"error": "This sign-in has expired. Start again."}


def login_cancel(lid: str) -> dict:
    _login_close(lid)
    return {"ok": True}

