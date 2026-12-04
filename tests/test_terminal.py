import json
import os

import pytest
from starlette.websockets import WebSocketDisconnect

from conftest import TOKEN


def read_until(ws, needle, limit=200):
    out = ""
    for _ in range(limit):
        msg = ws.receive()
        if msg.get("bytes"):
            out += msg["bytes"].decode(errors="replace")
        elif msg.get("text"):
            out += msg["text"]
        if needle in out:
            return out
    raise AssertionError(f"{needle!r} never appeared in: {out[-500:]!r}")


def open_terminal(client, query, headers=None):
    return client.websocket_connect("/ws/terminal?" + query, headers=headers or {})


@pytest.mark.parametrize("which", ["hub", "agent"])
def test_terminal_starts_in_folder(request, which, workdir):
    client = request.getfixturevalue(which)
    headers = {"Authorization": f"Bearer {TOKEN}"} if which == "agent" else {}
    with open_terminal(client, f"cwd={workdir}", headers) as ws:
        first = json.loads(ws.receive_text())
        assert first["type"] == "session_id" and first["session_id"]
        ws.send_bytes(b"echo at-$(pwd)-done\r")
        read_until(ws, f"at-{workdir}-done")


def test_agent_terminal_needs_token(agent_module):
    from fastapi.testclient import TestClient
    bare = TestClient(agent_module.app)
    with pytest.raises(WebSocketDisconnect):
        with bare.websocket_connect("/ws/terminal") as ws:
            ws.receive_text()


def test_agent_api_needs_token(agent_module):
    from fastapi.testclient import TestClient
    bare = TestClient(agent_module.app)
    assert bare.get("/api/files").status_code in (401, 403)
    wrong = TestClient(agent_module.app, headers={"Authorization": "Bearer wrong"})
    assert wrong.get("/api/files").status_code in (401, 403)
