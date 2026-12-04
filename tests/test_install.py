"""The hub hands out its installer and code, for adding a machine (backend/bundle.py)."""
import io
import tarfile


def test_installer_served(hub):
    res = hub.get("/install.sh")
    assert res.status_code == 200
    assert res.text.startswith("#!/usr/bin/env bash")
    assert "--agent" in res.text


def test_bundle_holds_the_agent(hub):
    res = hub.get("/install/nexmesh.tar.gz")
    assert res.status_code == 200
    names = tarfile.open(fileobj=io.BytesIO(res.content)).getnames()
    for needed in ("agent/agent.py", "agent/requirements.txt", "backend/machine.py",
                   "backend/acp.py", "deploy/install-acp.sh", "deploy/nexmesh", "install.sh", ".nexmesh-version"):
        assert needed in names, needed
    for name in names:
        assert "__pycache__" not in name and not name.endswith(".pyc")
        assert not name.startswith((".venv", ".git/", "tests/", "static/", "templates/"))
        assert not name.endswith(".env")
    version = tarfile.open(fileobj=io.BytesIO(res.content)).extractfile(".nexmesh-version").read().decode().strip()
    assert res.headers["x-nexmesh-version"] == version


def test_bundle_keeps_scripts_executable(hub):
    tar = tarfile.open(fileobj=io.BytesIO(hub.get("/install/nexmesh.tar.gz").content))
    assert tar.getmember("install.sh").mode & 0o111
    assert tar.getmember("deploy/nexmesh").mode & 0o111
    assert not tar.getmember("backend/acp.py").mode & 0o111


def test_install_files_need_tailscale(hub_app):
    from fastapi.testclient import TestClient
    outsider = TestClient(hub_app, client=("127.0.0.1", 50000))
    assert outsider.get("/install/nexmesh.tar.gz", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 403
