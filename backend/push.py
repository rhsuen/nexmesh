import asyncio
import json
import logging
import os
from urllib.parse import urlparse

from pywebpush import webpush, WebPushException

from backend.config import PUSH_SUBS_FILE, VAPID_PRIVATE_KEY, VAPID_PUBLIC_KEY_FILE, VAPID_SUBJECT
from backend.storage import delete_push_subscriptions, load_push_subscriptions

log = logging.getLogger("nexmesh.push")
if not log.handlers:      # uvicorn only sets up its own loggers: without this the lines below at info level would never show
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
    log.addHandler(_handler)
    log.setLevel(logging.INFO)
    log.propagate = False

# A notification that cannot be delivered now (the phone is off, out of signal) is kept this long by the
# push service and delivered when the device is back. With 0 it would be thrown away at once.
PUSH_TTL = 6 * 3600
GONE = (404, 410)       # the subscription no longer exists: the app was removed, or the permission withdrawn


def get_vapid_public_key() -> str:
    try:
        with open(VAPID_PUBLIC_KEY_FILE) as f:
            return f.read().strip()
    except Exception:
        return ""


def ensure_vapid_keys() -> bool:
    """Make the key pair a push is signed with, when this hub has none. True when the public key is new
    (or changed): devices that subscribed with an earlier one cannot be written to any more and must
    subscribe again, so the caller forgets them."""
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid
    from py_vapid.utils import b64urlencode

    created = False
    if os.path.isfile(VAPID_PRIVATE_KEY):
        vapid = Vapid.from_file(VAPID_PRIVATE_KEY)
    else:
        vapid = Vapid()
        vapid.generate_keys()
        os.makedirs(os.path.dirname(VAPID_PRIVATE_KEY), exist_ok=True)
        fd = os.open(VAPID_PRIVATE_KEY, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)    # the private key: this user only
        with os.fdopen(fd, "wb") as f:
            f.write(vapid.private_pem())
        created = True
        log.info("push: made a new key pair")
    public = b64urlencode(vapid.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
    if public != get_vapid_public_key():                  # new, or left over from another private key
        with open(VAPID_PUBLIC_KEY_FILE, "w") as f:
            f.write(public)
        created = True
    return created


def load_push_subscriptions_legacy() -> list:
    try:
        with open(PUSH_SUBS_FILE) as f:
            return json.load(f)
    except Exception:
        return []


def _service(sub: dict) -> str:
    """Which push service a subscription belongs to, for the log (never the address itself: it is a secret)."""
    return urlparse(sub.get("endpoint") or "").netloc or "unknown"


async def send_push_notification(title: str, body: str, tag: str = "") -> int:
    """Tell every subscribed device; returns how many accepted it. A tag keeps one notification per task: without it the second one
    would replace the first."""
    subscriptions = await load_push_subscriptions()
    if not subscriptions:
        return 0

    payload = json.dumps({"title": title, "body": body, "tag": tag})
    subs_snapshot = list(subscriptions)

    def _send():
        dead, sent = [], 0
        for sub in subs_snapshot:
            try:
                # pywebpush writes into the claims it is given (the service's address, an expiry): a
                # shared dict would carry the first service's address to every other one, and Apple
                # and Google reject that
                webpush(
                    subscription_info=sub,
                    data=payload,
                    vapid_private_key=VAPID_PRIVATE_KEY,
                    vapid_claims={"sub": VAPID_SUBJECT},
                    ttl=PUSH_TTL,
                )
                sent += 1
            except WebPushException as e:
                status = getattr(e.response, "status_code", None)
                if status in GONE:
                    dead.append(sub)
                    log.info("push: %s says the subscription is gone (%s); removed", _service(sub), status)
                else:
                    detail = (getattr(e.response, "text", "") or str(e))[:200]
                    log.warning("push to %s failed (%s): %s", _service(sub), status or "no answer", detail)
            except Exception as e:
                log.warning("push to %s failed: %s", _service(sub), str(e)[:200] or type(e).__name__)
        if sent < len(subs_snapshot) - len(dead):
            log.warning("push: %d of %d notifications were delivered", sent, len(subs_snapshot))
        return dead, sent

    dead, sent = await asyncio.to_thread(_send)
    log.info("push: %r sent to %d of %d device(s)", tag or title, sent, len(subs_snapshot))
    if dead:
        await delete_push_subscriptions(dead)
    return sent


def describe(project_dir: str, machine: str, text: str = "", failure: str = "") -> tuple:
    """(title, body) of a finished task: which project on which machine, and how it ended."""
    project = os.path.basename((project_dir or "").rstrip("/")) or "NexMesh"
    title = f"{project} · {machine}" if machine else project
    if failure:
        return title, "Failed: " + failure[:140]
    return title, (text or "").strip()[:140] or "Task finished"


def describe_ask(project_dir: str, machine: str, ev: dict) -> tuple:
    """(title, body) when the agent stops to wait for the user: a permission to grant, or a question."""
    project = os.path.basename((project_dir or "").rstrip("/")) or "NexMesh"
    title = f"{project} · {machine}" if machine else project
    if ev.get("type") == "elicitation":
        return title, ("Has a question for you: " + str(ev.get("message") or "").strip())[:140].rstrip(": ")
    inp = ev.get("input") if isinstance(ev.get("input"), dict) else {}
    what = str(inp.get("command") or inp.get("file_path") or inp.get("path") or ev.get("title") or "").strip()
    tool = str(ev.get("tool") or "a tool")
    return title, (f"Needs your OK to run {tool}" + (f": {what}" if what and what != tool else ""))[:140]


def asks_user(ev: dict) -> bool:
    """An event that leaves the agent waiting on the user."""
    return isinstance(ev, dict) and ev.get("type") in ("permission", "elicitation") and bool(ev.get("request_id"))


async def first_to_ask(r, task_id: str, request_id: str) -> bool:
    """True once per question, however many streams of the task see it."""
    return bool(await r.set(f"nexus:task:{task_id}:asked:{request_id}", "1", nx=True, ex=3600))


async def first_to_tell(r, task_id: str) -> bool:
    """True for the first caller of a task, False for the rest. A finished task is seen on every stream
    open for it (the page, the service worker, a reconnect), and each would otherwise send its own."""
    return bool(await r.set(f"nexus:task:{task_id}:notified", "1", nx=True, ex=3600))
