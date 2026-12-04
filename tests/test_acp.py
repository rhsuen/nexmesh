"""The parts of backend/acp.py that need no coding tool: what is accepted from the page, how the
agent's updates become the page's events, and how a stored chat is rebuilt.

A fake connection stands in for the agent, so nothing here starts a process.
"""
import asyncio
import json
import os
import tempfile

import pytest

from backend import acp


def run(coro):
    return asyncio.run(coro)


# ── What may be handed to an adapter ──

@pytest.mark.parametrize("name,ok", [
    ("sonnet", True), ("claude-opus-5-5", True), ("gpt-5.1-codex:high", True), ("anthropic/claude[1m]", True),
    ("-rf", False), ("--model", False), ("", False), ("a b", False), ("a;b", False), ("x" * 121, False), (None, False), (3, False),
])
def test_valid_model(name, ok):
    assert acp.valid_model(name) is ok


def test_valid_choice():
    assert acp.valid_choice("thought_level")
    assert not acp.valid_choice("")
    assert not acp.valid_choice("a b")
    assert not acp.valid_choice("x" * 41)


def test_clean_options_keeps_only_plain_pairs():
    assert acp.clean_options({"mode": "plan", "model": "opus", "bad": "--flag", "n": 3, 4: "a", "sp ace": "v"}) == \
        {"mode": "plan", "model": "opus"}
    assert acp.clean_options(None) == {}
    assert acp.clean_options(["mode"]) == {}


def test_is_auth_error():
    assert acp.is_auth_error(acp.AcpError("x", code=-32000))
    assert acp.is_auth_error(RuntimeError("Authentication required"))
    assert acp.is_auth_error(RuntimeError("You are Not Logged In"))
    assert not acp.is_auth_error(RuntimeError("boom"))


# ── Tool output ──

def test_clip_output_strips_a_code_fence_and_cuts_long_text():
    assert acp.clip_output("```\nhello\n```") == "hello"
    assert acp.clip_output("  plain  ") == "plain"
    assert acp.clip_output(None) == ""
    long = acp.clip_output("x" * (acp.MAX_OUTPUT + 5))
    assert long.endswith("… (output cut)") and len(long) < acp.MAX_OUTPUT + 30


def test_tool_content_splits_diffs_text_and_images():
    diffs, text, images = acp.tool_content([
        {"type": "diff", "path": "a.py", "oldText": "1", "newText": "2"},
        {"type": "diff", "path": "new.py", "newText": "x"},
        {"type": "content", "content": {"type": "text", "text": "one"}},
        {"type": "content", "content": {"type": "text", "text": "two"}},
        {"type": "content", "content": {"type": "image", "data": "QUJD", "mimeType": "image/jpeg"}},
        {"type": "content", "content": {"type": "image", "data": "QUJD"}},
        {"type": "diff"}, "junk", 5,
    ])
    assert diffs == [{"path": "a.py", "old": "1", "new": "2"}, {"path": "new.py", "old": None, "new": "x"}]
    assert text == "one\ntwo"
    assert images == [{"mime": "image/jpeg", "data": "QUJD"}, {"mime": "image/png", "data": "QUJD"}]
    assert acp.tool_content(None) == ([], "", [])


# ── Forms the agent asks the user to fill ──

def test_form_fields():
    fields = acp.form_fields({
        "required": ["name"],
        "properties": {
            "name": {"type": "string", "title": "Name"},
            "age": {"type": "integer"},
            "ok": {"type": "boolean", "default": True},
            "colour": {"oneOf": [{"const": "r", "title": "Red"}, {"const": "g"}]},
            "size": {"enum": ["s", "l"]},
            "tags": {"type": "array", "items": {"enum": ["a", "b"]}},
            "bad": "not a dict",
        },
    })
    by = {f["key"]: f for f in fields}
    assert list(by) == ["name", "age", "ok", "colour", "size", "tags"]
    assert by["name"]["kind"] == "text" and by["name"]["required"] and by["name"]["title"] == "Name"
    assert by["age"]["kind"] == "integer" and not by["age"]["required"]
    assert by["ok"]["kind"] == "bool" and by["ok"]["default"] is True
    assert by["colour"]["kind"] == "choice"
    assert by["colour"]["choices"] == [{"value": "r", "label": "Red", "desc": ""}, {"value": "g", "label": "g", "desc": ""}]
    assert [c["value"] for c in by["size"]["choices"]] == ["s", "l"]
    assert by["tags"]["kind"] == "multi" and [c["value"] for c in by["tags"]["choices"]] == ["a", "b"]
    assert acp.form_fields({}) == []


# ── What the user attaches ──

def test_clean_images_drops_what_is_not_valid():
    good = {"mime": "image/png", "data": "QUJD"}
    audio = {"mime": "audio/wav", "data": "QUJD"}
    assert acp.clean_images([good, audio]) == [
        {"type": "image", "mimeType": "image/png", "data": "QUJD"},
        {"type": "audio", "mimeType": "audio/wav", "data": "QUJD"}]
    assert acp.clean_images([
        {"mime": "image/svg+xml", "data": "QUJD"},        # not an allowed type
        {"mime": "image/png", "data": "not base64!"},     # not base64
        {"mime": "image/png", "data": ""},
        {"mime": "image/png"}, "junk",
    ]) == []
    assert len(acp.clean_images([good] * 9)) == acp.MAX_IMAGES
    assert acp.clean_images(None) == []


@pytest.fixture
def project():
    """A folder inside the test home, which is where @-mentions may point."""
    folder = tempfile.mkdtemp(dir=acp.HOME, prefix="mention-")
    with open(os.path.join(folder, "notes.txt"), "w") as f:
        f.write("hello")
    with open(os.path.join(folder, "big.txt"), "w") as f:
        f.write("x" * (acp.MAX_EMBED_BYTES + 1))
    return os.path.realpath(folder)


def test_mention_embeds_a_small_file_or_links_it(project):
    [block] = acp.mention_blocks("look at @notes.txt please", project, embed=True)
    assert block["type"] == "resource"
    assert block["resource"]["text"] == "hello" and block["resource"]["uri"] == "file://" + os.path.join(project, "notes.txt")
    [link] = acp.mention_blocks("see @notes.txt", project, embed=False)
    assert link["type"] == "resource_link" and link["name"] == "notes.txt"
    [big] = acp.mention_blocks("see @big.txt", project, embed=True)
    assert big["type"] == "resource_link"


def test_mention_ignores_what_it_should(project):
    assert acp.mention_blocks("mail me@notes.txt", project, embed=True) == []     # an e-mail, not a mention
    assert acp.mention_blocks("@missing.txt", project, embed=True) == []
    assert acp.mention_blocks("@/etc/passwd", project, embed=True) == []          # outside the home folder
    assert acp.mention_blocks("@../../../../etc/passwd", project, embed=True) == []
    assert len(acp.mention_blocks("@notes.txt @notes.txt", project, embed=True)) == 1
    [block] = acp.mention_blocks("(see @notes.txt.)", project, embed=True)         # trailing punctuation
    assert block["resource"]["text"] == "hello"


def test_session_context(project):
    caps = {"sessionCapabilities": {"additionalDirectories": {}, "systemPrompt": {}}}
    ctx = acp.session_context(caps, {"dirs": [project, "/etc", "relative", 5], "system": "  be brief  "})
    assert ctx["additionalDirectories"] == [project]
    assert ctx["systemPrompt"] == {"mode": "append", "content": [{"type": "text", "text": "be brief"}]}
    assert acp.session_context({}, {"dirs": [project], "system": "x"}) == {}      # the agent cannot take them
    assert acp.session_context(caps, "junk") == {}


# ── MCP servers the user configured ──

def test_load_mcp_servers(tmp_path, monkeypatch):
    monkeypatch.setattr(acp, "DATA_DIR", str(tmp_path))
    caps = {"mcpCapabilities": {"http": True}}
    assert acp.load_mcp_servers(caps) == []                                       # no mcp.json
    (tmp_path / "mcp.json").write_text(json.dumps({"mcpServers": {
        "local": {"command": "npx", "args": ["-y", "x"], "env": {"K": "v"}},
        "off": {"command": "npx", "disabled": True},
        "web": {"url": "https://example.com/mcp", "headers": {"Authorization": "t"}},
        "stream": {"url": "https://example.com/sse", "type": "sse"},
        "junk": "text",
    }}))
    out = acp.load_mcp_servers(caps)
    assert [s["name"] for s in out] == ["local", "web"]                           # sse not offered by this agent
    assert out[0] == {"name": "local", "command": "npx", "args": ["-y", "x"], "env": [{"name": "K", "value": "v"}]}
    assert out[1]["type"] == "http" and out[1]["headers"] == [{"name": "Authorization", "value": "t"}]
    with_acp = acp.load_mcp_servers({"mcpCapabilities": {"acp": True}})
    assert with_acp[0] == {"type": "acp", "serverId": acp.NEXMESH_MCP_ID, "name": "nexmesh"}
    (tmp_path / "mcp.json").write_text("{not json")
    assert acp.load_mcp_servers(caps) == []


# ── Settings and dates ──

def test_models_payload():
    data = {"options": [
        {"id": "model", "category": "model", "current": "sonnet", "choices": [
            {"id": "default", "name": "Default", "description": ""},
            {"id": "sonnet", "name": "Sonnet", "description": "d"},
            {"id": "weird-one", "name": "Weird", "description": ""}]},
        {"id": "mode", "category": "mode", "current": "default", "choices": []},
    ]}
    payload = acp.models_payload("claude", data)
    assert payload["current"] == "sonnet" and payload["source"] == "acp"
    assert [(m["id"], m["main"]) for m in payload["models"]] == [("sonnet", True), ("weird-one", False)]
    assert [o["id"] for o in payload["options"]] == ["mode"]
    assert payload["options"][0]["current"] == "bypassPermissions"                # the agent's own default wins
    other = acp.models_payload("codex", data)
    assert [m["id"] for m in other["models"]] == ["default", "sonnet", "weird-one"]


def test_epoch():
    assert acp._epoch(1_700_000_000) == 1_700_000_000
    assert acp._epoch(1_700_000_000_000) == 1_700_000_000                         # milliseconds
    assert acp._epoch("2023-11-14T22:13:20Z") == 1_700_000_000
    assert acp._epoch("not a date") == 0 and acp._epoch("") == 0 and acp._epoch(None) == 0


# ── Signing in from the page ──

def _login(out: bytes, code=None):
    return acp._login_view({"id": "i", "provider": "claude", "out": out, "exit": code})


def test_login_view_finds_the_link_and_what_it_wants():
    view = _login(b"\x1b[1mOpen\x1b[0m https://claude.ai/oauth/authorize?x=1.\nPaste the code here: ")
    assert view["url"] == "https://claude.ai/oauth/authorize?x=1"
    assert view["wantsInput"] and not view["code"] and not view["done"]
    assert "\x1b" not in view["tail"]
    device = _login(b"Go to https://example.com/device and enter ABCD-1234")
    assert device["code"] == "ABCD-1234" and not device["wantsInput"]
    assert _login(b"no link here")["url"] == ""
    assert _login(b"x", code=0)["ok"] and _login(b"x", code=0)["done"]
    assert _login(b"x", code=1)["done"] and not _login(b"x", code=1)["ok"]


# ── Agent updates become page events ──

def translate(*updates, session_id=None, translator=None):
    """Feed updates to a translator; return the events it pushed, as dicts."""
    events = []

    async def push(text):
        events.append(json.loads(text))

    t = translator or acp.EventTranslator(push)
    t._push = push

    async def go():
        for u in updates:
            await t.handle(u, session_id)

    run(go())
    return events, t


def chunk(text, kind="agent_message_chunk"):
    return {"sessionUpdate": kind, "content": {"type": "text", "text": text}}


def test_text_streams_in_one_block_until_a_tool_interrupts():
    events, t = translate(
        chunk("Hel"), chunk("lo"),
        {"sessionUpdate": "tool_call", "toolCallId": "t1", "kind": "read", "title": "Read a.py", "status": "completed"},
        chunk("Done"))
    kinds = [(e["type"], e.get("index")) for e in events]
    assert kinds == [("text_start", 0), ("text_delta", 0), ("text_delta", 0), ("assistant", None),
                     ("tool_result", None), ("text_start", 1), ("text_delta", 1)]
    assert t.text == "Done" and t.saw_output


def test_thoughts_and_titles_and_notices():
    events, _ = translate(
        chunk("thinking…", "agent_thought_chunk"),
        {"sessionUpdate": "session_info_update", "title": "  Fix bug  "},
        {"sessionUpdate": "session_info_update", "title": "   "},
        {"sessionUpdate": "notice", "severity": "warn", "title": "T", "description": "D"},
        {"sessionUpdate": "compaction_update", "status": "failed", "error": "E"},
        {"sessionUpdate": "compaction_update", "status": "in_progress"})
    assert events[0] == {"type": "thinking_delta", "text": "thinking…"}
    assert events[1] == {"type": "session_title", "title": "Fix bug"}
    assert events[2] == {"type": "notice", "severity": "warn", "title": "T", "description": "D"}
    assert events[3]["severity"] == "error" and events[3]["description"] == "E"
    assert events[4]["title"] == "Compacting the conversation…" and len(events) == 5


def test_plans():
    events, _ = translate(
        {"sessionUpdate": "plan", "entries": [{"content": "a", "status": "done"}, {"content": "b"}, "junk"]},
        {"sessionUpdate": "plan_update", "plan": {"planId": "p", "type": "markdown", "markdown": "# Plan"}},
        {"sessionUpdate": "plan_update", "plan": {"planId": "q", "entries": [{"content": "c"}]}},
        {"sessionUpdate": "plan_removed", "planId": "p"})
    assert events[0]["entries"] == [{"content": "a", "status": "done", "priority": "medium"},
                                    {"content": "b", "status": "pending", "priority": "medium"}]
    assert events[1] == {"type": "plan", "plan_id": "p", "markdown": "# Plan", "entries": []}
    assert events[2]["plan_id"] == "q" and events[2]["entries"][0]["content"] == "c"
    assert events[3] == {"type": "plan_removed", "plan_id": "p"}


def test_claude_tool_call_waits_for_its_input_then_reports_the_result():
    meta = {"claudeCode": {"toolName": "Bash"}}
    events, _ = translate(
        {"sessionUpdate": "tool_call", "toolCallId": "c", "_meta": meta, "rawInput": {}},               # input still empty
        {"sessionUpdate": "tool_call_update", "toolCallId": "c", "_meta": meta, "rawInput": {"command": "ls"}},
        {"sessionUpdate": "tool_call_update", "toolCallId": "c", "status": "completed",
         "content": [{"type": "content", "content": {"type": "text", "text": "a.py"}}]},
        {"sessionUpdate": "tool_call_update", "toolCallId": "c", "status": "completed"})               # a late repeat must not blank the result
    assert [e["type"] for e in events] == ["assistant", "tool_result"]
    block = events[0]["message"]["content"][0]
    assert block == {"type": "tool_use", "id": "c", "name": "Bash", "input": {"command": "ls"}}
    assert events[1]["output"] == "a.py" and events[1]["status"] == "completed"


def test_other_agents_tool_call_is_shown_when_finished():
    events, _ = translate(
        {"sessionUpdate": "tool_call", "toolCallId": "x", "kind": "edit", "title": "Edit a.py", "status": "in_progress"},
        {"sessionUpdate": "tool_call_update", "toolCallId": "x", "status": "failed", "rawOutput": "denied",
         "content": [{"type": "diff", "path": "a.py", "oldText": "1", "newText": "2"}]})
    assert [e["type"] for e in events] == ["assistant", "tool_result"]
    assert events[0]["message"]["content"][0]["name"] == "edit"
    assert events[0]["message"]["content"][0]["input"] == {"title": "Edit a.py"}
    assert events[1]["status"] == "failed" and events[1]["output"] == "denied"
    assert events[1]["diffs"] == [{"path": "a.py", "old": "1", "new": "2"}]
    assert translate({"sessionUpdate": "tool_call", "kind": "read"})[0] == []                     # no id: ignored


def test_usage_and_rate_limit():
    events, t = translate({"sessionUpdate": "usage_update", "cost": {"amount": 0.25}, "size": 1000,
                           "_meta": {"_claude/rateLimit": {"status": "allowed"}}})
    assert t.cost == 0.25 and t.context_size == 1000
    assert events == [{"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}}]


def test_commands_are_announced_once_the_session_is_known():
    events, t = translate({"sessionUpdate": "available_commands_update", "availableCommands": [{"name": "compact"}, {}]})
    assert t.commands == ["compact"] and events == []                                             # no session yet
    t.info = {"session_id": "s", "model": "m", "cwd": "/c", "mode": "plan"}
    events, _ = translate({"sessionUpdate": "available_commands_update", "availableCommands": [{"name": "review"}]}, translator=t)
    assert events[0]["subtype"] == "init" and events[0]["slash_commands"] == ["review"]
    assert events[0]["permissionMode"] == "plan"


def test_settings_changes_are_passed_on_only_once_accepted():
    update = {"sessionUpdate": "config_option_update",
              "configOptions": [{"id": "thinking", "currentValue": True}, {"id": "model", "currentValue": "opus"},
                                {"id": "n", "currentValue": 3}]}
    assert translate(update)[0] == []
    t = acp.EventTranslator(None)
    t.accept_config = True
    events, _ = translate(update, {"sessionUpdate": "current_mode_update", "currentModeId": "plan"}, translator=t)
    assert events[0] == {"type": "config_update", "changes": {"thinking": "true", "model": "opus"}}
    assert events[1] == {"type": "config_update", "changes": {"mode": "plan"}}


def test_subagent_updates_stay_in_their_own_card():
    t = acp.EventTranslator(None)
    t.main_sid = "main"
    events, _ = translate(      # the main session announces the subagent; the subagent's own session reports its work
        {"sessionUpdate": "subagent_update", "sessionId": "kid", "title": "Search", "state": {"state": "running"}},
        session_id="main", translator=t)
    more, _ = translate({"sessionUpdate": "tool_call", "toolCallId": "k1", "title": "Grep foo"}, chunk("found it"),
                        session_id="kid", translator=t)
    events += more
    assert t.children_running()
    assert events[0]["type"] == "subagent" and events[0]["title"] == "Search"
    assert events[1]["activity"] == "Grep foo" and events[2]["activity"] == "found it"
    assert not any(e["type"] in ("text_start", "assistant") for e in events)                       # not in the main chat
    done, _ = translate({"sessionUpdate": "subagent_update", "sessionId": "kid", "state": {"state": "completed"}}, translator=t)
    assert done[0]["state"] == "completed" and not t.children_running()


def test_prompt_suggestions_are_trimmed():
    events, t = translate({"sessionUpdate": "prompt_suggestions_update", "suggestions": [
        {"prompt": [{"type": "text", "text": " run the tests "}]}, {"prompt": []}, None] + [
        {"prompt": [{"type": "text", "text": str(i)}]} for i in range(6)]})
    assert t.suggested and events[0]["items"] == ["run the tests", "0", "1", "2"]


def test_a_huge_picture_from_the_agent_is_dropped():
    events, _ = translate({"sessionUpdate": "agent_message_chunk",
                           "content": {"type": "image", "data": "A" * (acp.MAX_AGENT_IMAGE_B64 + 1)}})
    assert events == []
    events, t = translate({"sessionUpdate": "agent_message_chunk",
                           "content": {"type": "image", "data": "QUJD", "mimeType": "image/webp"}})
    assert events == [{"type": "agent_image", "mime": "image/webp", "data": "QUJD"}] and t.saw_output


# ── Rebuilding a stored chat ──

class FakeConnection:
    """Replays updates into the callback as `session/load` would."""

    def __init__(self, updates, on_update):
        self.updates, self.on_update, self.closed = updates, on_update, False

    async def call(self, method, params, timeout=None):
        assert method == "session/load"
        for u in self.updates:
            await self.on_update(u)
        return {}

    async def close(self):
        self.closed = True


def replay(monkeypatch, updates, caps=None, connected=True):
    conns = []

    async def sessions(provider):
        return [{"session_id": "S", "cwd": acp.HOME}]

    async def short(provider, cwd, on_update=None):
        if not connected:
            return None, None, {}
        conn = FakeConnection(updates, on_update)
        conns.append(conn)
        return object(), conn, {"loadSession": True} if caps is None else caps

    monkeypatch.setattr(acp, "list_sessions", sessions)
    monkeypatch.setattr(acp, "_short_connection", short)
    result = run(acp._load_history("claude", "S"))
    assert all(c.closed for c in conns)
    return result


def user(text):
    return chunk(text, "user_message_chunk")


def test_history_groups_messages_and_tools(monkeypatch):
    messages = replay(monkeypatch, [
        user("fix "), user("the bug"),
        chunk("Looking"), chunk(" now"),
        {"sessionUpdate": "tool_call", "toolCallId": "t", "kind": "read", "title": "Read a.py"},
        {"sessionUpdate": "tool_call_update", "toolCallId": "t", "status": "completed", "rawOutput": "code",
         "content": [{"type": "diff", "path": "a.py", "oldText": None, "newText": "x"}]},
        chunk("Done"),
        user("thanks"),
    ])
    assert messages[0] == {"role": "user", "text": "fix the bug"}
    assert messages[1]["role"] == "assistant"
    first, tool, last = messages[1]["blocks"]
    assert first == {"type": "text", "text": "Looking now"}
    assert tool["name"] == "read" and tool["input"] == {"title": "Read a.py"}
    assert tool["output"] == "code" and tool["status"] == "completed"
    assert tool["diffs"] == [{"path": "a.py", "old": None, "new": "x"}]
    assert last == {"type": "text", "text": "Done"}
    assert messages[2] == {"role": "user", "text": "thanks"}


def test_history_hides_the_tools_own_housekeeping(monkeypatch):
    messages = replay(monkeypatch, [user("<system-reminder>x</system-reminder>"), user("<command-name>/model"),
                                    chunk("hi")])
    assert messages == [{"role": "assistant", "blocks": [{"type": "text", "text": "hi"}]}]


def test_history_is_none_when_the_agent_cannot_load_it(monkeypatch):
    assert replay(monkeypatch, [chunk("x")], caps={}) is None
    assert replay(monkeypatch, [chunk("x")], connected=False) is None


def test_pictures_leave_the_history_and_are_fetched_one_by_one():
    messages = [{"role": "assistant", "blocks": [
        {"type": "tool_use", "images": [{"mime": "image/png", "data": "QUJD"}, {"mime": "image/gif", "data": "REVG"}]},
        {"type": "text", "text": "t"}]}]
    out = acp._detach_images("claude", "sess 1", messages)
    pics = out[0]["blocks"][0]["images"]
    assert [p["mime"] for p in pics] == ["image/png", "image/gif"]
    assert all("data" not in p for p in pics)
    assert pics[1]["src"] == "/api/session/image?session_id=sess%201&source=claude&n=1"
    assert run(acp.history_image("claude", "sess 1", 0)) == "QUJD"
    assert run(acp.history_image("claude", "sess 1", 1)) == "REVG"
    assert run(acp.history_image("claude", "sess 1", 2)) is None
    assert acp._detach_images("claude", "s", None) is None
