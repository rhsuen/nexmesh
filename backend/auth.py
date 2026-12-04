"""Who may use the hub: Tailscale decides.

Whoever reaches the hub can open a shell, read and write files and run the signed-in coding tools.
NexMesh keeps no passwords. Instead every request is checked against Tailscale:

* A request from a tailnet address is looked up with tailscaled (`tailscale whois`). It is let in
  when the device belongs to an allowed Tailscale user, or carries an allowed tag. By default the
  allowed user is whoever owns this machine in Tailscale; set others with NEXMESH_ALLOWED_USERS
  (comma-separated login names) and tags with NEXMESH_ALLOWED_TAGS (e.g. tag:nexmesh).
* A request from this machine itself (127.0.0.1 / ::1) is let in: whoever is on the machine has its
  shell already. A local proxy is the exception: when one forwards the request (`tailscale serve`
  adds Tailscale-User-Login; anything else adds X-Forwarded-For), the forwarded user is checked
  instead, and a forward with no Tailscale user (Funnel, or any other proxy) is refused.
* Anything else is refused.

Two checks guard against other web pages open in the same browser, which Tailscale cannot tell
apart from you:

* the Host header must be an address of this machine (an IP address, a dotless or *.ts.net
  name, localhost, or NEXMESH_ALLOWED_HOSTS), which stops DNS rebinding;
* a request that changes something, and every WebSocket (the terminal), must come from the hub's
  own page (Origin matches Host).
"""
import ipaddress
import json
import logging
import os
import socket
import time
from typing import Optional

import httpx

log = logging.getLogger("nexmesh.auth")

SOCKET = os.environ.get("NEXMESH_TAILSCALE_SOCKET") or next(
    (p for p in ("/run/tailscale/tailscaled.sock", "/var/run/tailscale/tailscaled.sock") if os.path.exists(p)),
    "/run/tailscale/tailscaled.sock")


def _list(name: str) -> set:
    return {v.strip().lower() for v in (os.environ.get(name) or "").split(",") if v.strip()}


EXTRA_USERS = _list("NEXMESH_ALLOWED_USERS")
ALLOWED_TAGS = _list("NEXMESH_ALLOWED_TAGS")
ALLOWED_HOSTS = _list("NEXMESH_ALLOWED_HOSTS")
HOSTNAME = socket.gethostname().lower()

_PROXY_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "tailscale-user-login")
_CACHE_OK, _CACHE_FAIL = 60, 10        # seconds a lookup is remembered
_who_cache: dict = {}                  # ip -> (expires, identity or None)
_owner: dict = {"at": 0.0, "login": None}


# ── Asking tailscaled ────────────────────────────────────────────────────────

async def _localapi(path: str) -> Optional[dict]:
    try:
        transport = httpx.AsyncHTTPTransport(uds=SOCKET)
        async with httpx.AsyncClient(transport=transport, timeout=3) as client:
            res = await client.get(f"http://local-tailscaled.sock/localapi/v0/{path}",
                                   headers={"Sec-Tailscale": "localapi"})
        return res.json() if res.status_code == 200 else None
    except (httpx.HTTPError, OSError, ValueError) as exc:
        log.warning("tailscaled did not answer %s: %s", path.split("?")[0], exc)
        return None


async def owner_login() -> Optional[str]:
    """The Tailscale user this machine belongs to (None when it is tagged, or Tailscale is off)."""
    if time.time() - _owner["at"] < 300 and _owner["login"]:
        return _owner["login"]
    status = await _localapi("status?peers=false")
    login = None
    if status and status.get("Self") and not status["Self"].get("Tags"):
        user = (status.get("User") or {}).get(str(status["Self"].get("UserID")), {})
        login = (user.get("LoginName") or "").lower() or None
    _owner.update(at=time.time(), login=login)
    return login


async def whois(ip: str) -> Optional[dict]:
    """{"login", "tags", "device"} for a tailnet address, or None if tailscaled does not know it."""
    hit = _who_cache.get(ip)
    if hit and hit[0] > time.time():
        return hit[1]
    addr = f"[{ip}]:1" if ":" in ip else f"{ip}:1"
    data = await _localapi(f"whois?addr={addr}")
    who = None
    if data and data.get("Node"):
        node = data["Node"]
        tags = [t.lower() for t in (node.get("Tags") or [])]
        login = "" if tags else ((data.get("UserProfile") or {}).get("LoginName") or "").lower()
        who = {"login": login, "tags": tags, "device": node.get("ComputedName") or node.get("Name", "")}
    _who_cache[ip] = (time.time() + (_CACHE_OK if who else _CACHE_FAIL), who)
    return who


async def allowed_users() -> set:
    owner = await owner_login()
    return EXTRA_USERS | ({owner} if owner else set())


async def _identity_ok(login: str, tags: list) -> bool:
    if tags:
        return bool(ALLOWED_TAGS.intersection(tags))
    return bool(login) and login.lower() in await allowed_users()


# ── The checks ───────────────────────────────────────────────────────────────

def _headers(scope) -> dict:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}


def _hostname(host_header: str) -> str:
    host = host_header.strip().lower()
    if host.startswith("["):              # [v6]:port
        return host[1:host.find("]")] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def host_ok(host_header: str) -> bool:
    """The address the browser used must be this machine's, not a name a web page controls."""
    name = _hostname(host_header)
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return ("." not in name or name.endswith(".ts.net") or name == "localhost"
            or name == HOSTNAME or name in ALLOWED_HOSTS)


def origin_ok(headers: dict) -> bool:
    """Requests that change something must come from the hub's own page. Programs that send no
    Origin (curl, the remote agents) pass; a browser always sends one with these requests."""
    origin = headers.get("origin")
    if origin is None:
        return True
    if origin == "null":
        return False
    netloc = origin.split("://", 1)[-1].rstrip("/").lower()
    return netloc == headers.get("host", "").lower()


async def check(scope) -> Optional[str]:
    """None when the request may go on, otherwise why not (shown to the person)."""
    headers = _headers(scope)
    if not host_ok(headers.get("host", "")):
        return "Open NexMesh by this machine's Tailscale address or name."
    changes = scope["type"] == "websocket" or scope.get("method", "GET") not in ("GET", "HEAD", "OPTIONS")
    if changes and not origin_ok(headers):
        return "This request came from another web page."

    ip = (scope.get("client") or ("", 0))[0] or ""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return "Unknown address."
    if addr.is_loopback:
        if not any(h in headers for h in _PROXY_HEADERS):
            return None                                      # someone on this machine
        login = headers.get("tailscale-user-login", "")
        if login and await _identity_ok(login, []):          # tailscale serve, from the tailnet
            return None
        return "Only Tailscale users this hub allows can use it (a forwarded request had none)."

    who = await whois(ip)
    if who is None:
        if await owner_login() is None and not ALLOWED_TAGS and not EXTRA_USERS:
            return "Tailscale is not running on the hub, so NexMesh cannot tell who you are."
        return "NexMesh can only be used over Tailscale."
    if await _identity_ok(who["login"], who["tags"]):
        return None
    log.warning("refused %s (%s, %s)", ip, who["login"] or ",".join(who["tags"]), who["device"])
    return f"{who['login'] or 'This tagged device'} is not allowed to use this NexMesh."


_PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>NexMesh</title>
<style>body{{font:16px system-ui,sans-serif;background:#f2eee6;color:#2a3240;display:flex;
align-items:center;justify-content:center;min-height:90vh;margin:0;padding:24px}}
main{{max-width:420px;text-align:center;line-height:1.6}}h1{{font-size:20px}}
@media (prefers-color-scheme:dark){{body{{background:#1e2127;color:#dcd9d2}}}}</style></head>
<body><main><h1>NexMesh is not available here</h1><p>{reason}</p></main></body></html>"""


class TailscaleAuthMiddleware:
    """Pure ASGI, so the terminal's WebSocket is checked as well as ordinary requests."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        reason = await check(scope)
        if reason is None:
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4403})
            return
        path = scope.get("path", "")
        if path.startswith("/api/") or path.startswith("/ws/"):
            body, ctype = json.dumps({"error": reason}).encode(), b"application/json"
        else:
            from html import escape
            body, ctype = _PAGE.format(reason=escape(reason)).encode(), b"text/html; charset=utf-8"
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", ctype), (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": body})
