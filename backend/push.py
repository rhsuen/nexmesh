import asyncio
import json

from pywebpush import webpush, WebPushException

from backend.storage import delete_push_subscriptions, load_push_subscriptions

VAPID_PRIVATE_KEY = "/home/youruser/claude-web/vapid_private.pem"
VAPID_PUBLIC_KEY_FILE = "/home/youruser/claude-web/vapid_public.txt"
VAPID_CLAIMS = {"sub": "mailto:admin@localhost"}
PUSH_SUBS_FILE = "/home/youruser/claude-web/push_subscriptions.json"


def get_vapid_public_key() -> str:
    try:
        with open(VAPID_PUBLIC_KEY_FILE) as f:
            return f.read().strip()
    except Exception:
        return ""


def load_push_subscriptions_legacy() -> list:
    try:
        with open(PUSH_SUBS_FILE) as f:
            return json.load(f)
    except Exception:
        return []


async def send_push_notification(title: str, body: str):
    subscriptions = await load_push_subscriptions()
    if not subscriptions:
        return

    payload = json.dumps({"title": title, "body": body})
    subs_snapshot = list(subscriptions)

    def _send():
        dead = []
        for sub in subs_snapshot:
            try:
                webpush(
                    subscription_info=sub,
                    data=payload,
                    vapid_private_key=VAPID_PRIVATE_KEY,
                    vapid_claims=VAPID_CLAIMS,
                )
            except WebPushException as e:
                if "410" in str(e) or "404" in str(e):
                    dead.append(sub)
            except Exception:
                pass
        return dead

    dead = await asyncio.to_thread(_send)
    if dead:
        await delete_push_subscriptions(dead)
