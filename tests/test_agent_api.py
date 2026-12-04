"""Tools, sessions and sign-in: shape only (no coding tool is installed in the test home)."""


def test_providers_shape(machine):
    data = machine.get("/api/providers").json()
    assert isinstance(data, list)
    for p in data:
        assert {"id", "name", "login", "webLogin"} <= set(p)


def test_sessions_list(machine):
    data = machine.get("/api/sessions").json()
    assert isinstance(data["sessions"], list)


def test_unknown_tool_refused(machine):
    assert machine.get("/api/session/history", params={"session_id": "x", "source": "nope"}).status_code == 400
    assert machine.get("/api/session/image", params={"session_id": "x", "n": 0, "source": "nope"}).status_code == 400
    assert machine.post("/api/session/delete", json={"source": "nope", "session_id": "x"}).status_code == 400
    assert machine.get("/api/commands", params={"provider": "nope"}).status_code in (200, 400)
    assert machine.get("/api/acp/auth/status", params={"provider": "nope"}).json()["state"] == "unavailable"
    assert machine.get("/api/acp/options", params={"provider": "nope"}).status_code == 404


def test_terminal_only_sign_in_refused(machine):
    res = machine.post("/api/acp/login/start", json={"provider": "nope"}).json()
    assert res.get("error")
    assert machine.get("/api/acp/login/status", params={"id": "missing"}).json().get("error")


def test_answers_to_unknown_turn(machine):
    assert machine.post("/api/permission", json={"task_id": "x", "request_id": "y"}).json() == {"ok": False}
    assert machine.post("/api/elicitation", json={"task_id": "x", "request_id": "y"}).json() == {"ok": False}
