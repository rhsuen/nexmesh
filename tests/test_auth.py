"""The hub's Tailscale check (backend/auth.py), for what does not need tailscaled."""
import pytest
from fastapi.testclient import TestClient

from backend import auth


@pytest.mark.parametrize("host,ok", [
    ("100.64.0.1:8089", True), ("[fd7a::1]:8089", True), ("localhost:8089", True),
    ("mybox", True), ("mybox.tail1234.ts.net", True),
    ("evil.example.com", False), ("attacker.com:8089", False), ("", False),
])
def test_host_ok(host, ok):
    assert auth.host_ok(host) is ok


@pytest.mark.parametrize("headers,ok", [
    ({"host": "h:1"}, True),                                   # no Origin: a program, not a page
    ({"host": "h:1", "origin": "http://h:1"}, True),
    ({"host": "h:1", "origin": "https://evil.example.com"}, False),
    ({"host": "h:1", "origin": "null"}, False),
])
def test_origin_ok(headers, ok):
    assert auth.origin_ok(headers) is ok


def test_local_request_through_proxy_refused(hub_app):
    client = TestClient(hub_app, client=("127.0.0.1", 50000))
    assert client.get("/api/files", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 403


def test_foreign_host_refused(hub_app):
    client = TestClient(hub_app, client=("127.0.0.1", 50000))
    assert client.get("/api/files", headers={"Host": "evil.example.com"}).status_code == 403


def test_cross_site_post_refused(hub_app):
    client = TestClient(hub_app, client=("127.0.0.1", 50000))
    res = client.post("/api/mkdir", json={"path": "/x", "name": "y"}, headers={"Origin": "https://evil.example.com"})
    assert res.status_code == 403


def test_cross_site_terminal_refused(hub_app):
    from starlette.websockets import WebSocketDisconnect
    client = TestClient(hub_app, client=("127.0.0.1", 50000))
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/terminal", headers={"Origin": "https://evil.example.com"}) as ws:
            ws.receive_text()
