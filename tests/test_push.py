"""Web Push: what is sent, to which service, and what happens when it fails. pywebpush is replaced by a
stand-in that behaves like the real one where it matters: it writes into the claims it is given."""
import asyncio
import json
import logging

import pytest
from pywebpush import WebPushException

from backend import push

FCM = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "keys": {}}
APPLE = {"endpoint": "https://web.push.apple.com/xyz", "keys": {}}


class Answer:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text


@pytest.fixture
def sender(monkeypatch):
    """Records what would be sent; `fail` maps an endpoint to the answer that service gives."""
    class Box:
        calls, removed, fail, subs = [], [], {}, [FCM, APPLE]
    box = Box()
    box.calls, box.removed, box.fail, box.subs = [], [], {}, [FCM, APPLE]

    def fake_webpush(subscription_info, data, vapid_private_key, vapid_claims, ttl=0, **_):
        origin = subscription_info["endpoint"].split("/", 3)
        if not vapid_claims.get("aud"):                          # as pywebpush does
            vapid_claims["aud"] = f"{origin[0]}//{origin[2]}"
        box.calls.append({"aud": vapid_claims["aud"], "sub": vapid_claims["sub"], "ttl": ttl, "data": json.loads(data)})
        if subscription_info["endpoint"] in box.fail:
            raise WebPushException("push failed", response=box.fail[subscription_info["endpoint"]])

    async def subscriptions():
        return list(box.subs)

    async def remove(gone):
        box.removed.extend(gone)

    monkeypatch.setattr(push, "webpush", fake_webpush)
    monkeypatch.setattr(push, "load_push_subscriptions", subscriptions)
    monkeypatch.setattr(push, "delete_push_subscriptions", remove)
    return box


def send(*args, **kwargs):
    asyncio.run(push.send_push_notification(*args, **kwargs))


def test_each_service_gets_its_own_address(sender):
    send("t", "b")
    send("t", "b")                       # a second notification: the claims must not carry over
    assert [c["aud"] for c in sender.calls] == [
        "https://fcm.googleapis.com", "https://web.push.apple.com"] * 2


def test_contact_is_valid_and_kept_for_a_while_when_the_device_is_away(sender):
    send("t", "b")
    assert all(c["sub"].startswith(("mailto:", "https://")) and "localhost" not in c["sub"] for c in sender.calls)
    assert all(c["ttl"] >= 3600 for c in sender.calls)


def test_the_tag_goes_with_the_message(sender):
    send("proj · box", "done", "task-7")
    assert sender.calls[0]["data"] == {"title": "proj · box", "body": "done", "tag": "task-7"}


def test_a_gone_subscription_is_removed_and_a_failing_service_is_logged(sender, caplog):
    sender.fail = {FCM["endpoint"]: Answer(410), APPLE["endpoint"]: Answer(403, "BadJwtToken")}
    with caplog.at_level(logging.INFO, logger="nexmesh.push"):
        send("t", "b")
    assert sender.removed == [FCM]                               # 410: gone; 403: kept, it may be fixed
    log = caplog.text
    assert "web.push.apple.com failed (403)" in log and "BadJwtToken" in log
    assert "fcm.googleapis.com" in log
    assert "/fcm/send/abc" not in log and "xyz" not in log      # a subscription address is a secret


def test_nothing_is_sent_without_subscriptions(sender):
    sender.subs = []
    send("t", "b")
    assert sender.calls == []


def test_describe():
    assert push.describe("/home/me/projects/weather-api/", "studio", "Fixed the cache.") == \
        ("weather-api · studio", "Fixed the cache.")
    assert push.describe("/home/me/x", "box", "") == ("x · box", "Task finished")
    assert push.describe("/home/me/x", "box", "partial", "model refused") == ("x · box", "Failed: model refused")
    assert push.describe("", "box") == ("NexMesh · box", "Task finished")
    assert push.describe("/p", "")[0] == "p"
    assert len(push.describe("/p", "m", "x" * 500)[1]) == 140


def test_the_contact_setting(monkeypatch):
    import importlib
    from backend import config
    try:
        monkeypatch.setenv("NEXMESH_VAPID_SUBJECT", "mailto:ops@example.com")
        assert importlib.reload(config).VAPID_SUBJECT == "mailto:ops@example.com"
        for bad in ("admin@localhost", "https://example.com/some/page", "ftp://example.com", "mailto:nobody"):
            monkeypatch.setenv("NEXMESH_VAPID_SUBJECT", bad)                    # forms a push service turns away
            assert importlib.reload(config).VAPID_SUBJECT == "https://github.com", bad
    finally:
        monkeypatch.delenv("NEXMESH_VAPID_SUBJECT", raising=False)
        importlib.reload(config)


def test_the_default_contact_is_accepted_by_the_signing_library(tmp_path):
    """Not through the stand-in: py_vapid's own check of the contact, with a key made by ensure_vapid_keys."""
    from py_vapid import Vapid
    from backend import config
    vapid = Vapid()
    vapid.generate_keys()
    for subject in (config.VAPID_SUBJECT, "mailto:ops@example.com", "https://example.com"):
        assert vapid.sign({"sub": subject, "aud": "https://web.push.apple.com", "exp": 9999999999}), subject


def test_keys_are_made_once_and_the_browser_gets_what_it_needs(tmp_path, monkeypatch):
    from backend import config
    private, public = tmp_path / "keys" / "private.pem", tmp_path / "keys" / "public.txt"
    monkeypatch.setattr(push, "VAPID_PRIVATE_KEY", str(private))
    monkeypatch.setattr(push, "VAPID_PUBLIC_KEY_FILE", str(public))
    assert push.ensure_vapid_keys() is True                                      # first start: new keys
    key = public.read_text()
    assert len(key) == 87 and key.startswith("B")                                # an uncompressed P-256 point, base64url
    assert oct(private.stat().st_mode & 0o777) == "0o600"                        # the private key is for this user only
    assert push.ensure_vapid_keys() is False and public.read_text() == key       # later starts change nothing
    private.unlink()                                                             # the private key is lost
    assert push.ensure_vapid_keys() is True and public.read_text() != key        # devices must subscribe again


def test_a_task_is_announced_once_however_many_streams_see_it_finish():
    import os
    import redis.asyncio as aioredis

    async def go():
        r = aioredis.from_url(os.environ["NEXMESH_REDIS_URL"], decode_responses=True)
        try:
            await r.delete("nexus:task:t-once:notified", "nexus:task:t-other:notified")
            first = await asyncio.gather(*(push.first_to_tell(r, "t-once") for _ in range(5)))
            other = await push.first_to_tell(r, "t-other")
            return first, other
        finally:
            await r.delete("nexus:task:t-once:notified", "nexus:task:t-other:notified")
            await r.aclose()

    first, other = asyncio.run(go())
    assert first.count(True) == 1 and first.count(False) == 4       # five streams, one notification
    assert other is True                                              # another task is not held back


def test_describe_a_question():
    perm = {"type": "permission", "request_id": "r1", "tool": "Bash", "input": {"command": "git push"}}
    assert push.describe_ask("/home/me/api", "gpu-box", perm) == ("api · gpu-box", "Needs your OK to run Bash: git push")
    assert push.describe_ask("/home/me/api", "", {"type": "permission", "request_id": "r", "tool": "Edit",
                                                   "input": {"file_path": "/a/b.py"}})[1] == "Needs your OK to run Edit: /a/b.py"
    assert push.describe_ask("/x", "m", {"type": "permission", "request_id": "r"})[1] == "Needs your OK to run a tool"
    ask = {"type": "elicitation", "request_id": "r2", "message": "Which database?"}
    assert push.describe_ask("/x", "m", ask)[1] == "Has a question for you: Which database?"
    assert push.describe_ask("/x", "m", {"type": "elicitation", "request_id": "r"})[1] == "Has a question for you"
    assert len(push.describe_ask("/x", "m", {**perm, "input": {"command": "y" * 500}})[1]) == 140
    assert push.asks_user(perm) and push.asks_user(ask)
    assert not push.asks_user({"type": "permission"}) and not push.asks_user({"type": "done"}) and not push.asks_user(None)


def test_a_question_is_announced_once_and_while_the_turn_waits(monkeypatch, tmp_path):
    import os
    import redis.asyncio as aioredis
    from backend import tasks

    sent, streamed = [], []

    async def turn(provider, message, cwd, sid, chosen, task_id, push_event, register, images, context):
        ev = json.dumps({"type": "permission", "request_id": "q1", "tool": "Bash", "input": {"command": "rm -rf build"}})
        await push_event(ev)
        await push_event(ev)                                     # seen again: still one notification
        await asyncio.sleep(0.05)
        assert [t for _, _, t in sent] == ["ask-t-ask"]          # told while it waits, not at the end
        await push_event(json.dumps({"type": "text_delta", "index": 0, "text": "ok"}))
        return "ok", "", True

    monkeypatch.setattr(tasks.acp, "run_turn", turn)

    async def go():
        r = aioredis.from_url(os.environ["NEXMESH_REDIS_URL"], decode_responses=True)
        await r.delete("nexus:task:t-ask:asked:q1", "nexus:task:t-ask:notified")

        async def get_redis():
            return r

        async def task_push(_r, _t, data):
            streamed.append(data)

        async def status(*_a):
            return "running"

        async def notify(title, body, tag):
            sent.append((title, body, tag))

        try:
            await tasks.run_task("t-ask", "hi", str(tmp_path), "", "claude", get_redis=get_redis, task_push=task_push,
                                 task_get_status=status, task_set_status=status, send_push_notification=notify,
                                 processes={}, default_workdir=str(tmp_path))
        finally:
            await r.delete("nexus:task:t-ask:asked:q1", "nexus:task:t-ask:notified")
            await r.aclose()

    asyncio.run(go())
    assert sent[0][1] == "Needs your OK to run Bash: rm -rf build" and sent[0][0].startswith(tmp_path.name)
    assert [t for _, _, t in sent] == ["ask-t-ask", "task-t-ask"]    # the question, then the end of the turn
    assert sum('"permission"' in s for s in streamed) == 2           # the page still gets every event
