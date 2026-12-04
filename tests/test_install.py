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


def _run_cli(tmp_path, settings: str, *args):
    import os
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    (tmp_path / "nexmesh.env").write_text(settings)
    env = dict(os.environ, NEXMESH_CONFIG_DIR=str(tmp_path))
    return subprocess.run(["bash", os.path.join(root, "deploy", "nexmesh"), *args],
                          capture_output=True, text=True, env=env, timeout=30)


def test_cli_reads_a_hub_settings_file(tmp_path):
    # a hub's settings have no NEXMESH_HUB; a missing setting must not stop the command
    res = _run_cli(tmp_path, "NEXMESH_HOST=100.64.0.1\nNEXMESH_PORT=8089\nNEXMESH_ROLE=hub\n", "url")
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "http://100.64.0.1:8089"


def test_cli_reads_an_agent_settings_file(tmp_path):
    res = _run_cli(tmp_path, "NEXMESH_HOST=100.64.0.2\nNEXMESH_PORT=8001\nNEXMESH_ROLE=agent\n"
                             "NEXMESH_HUB=http://100.64.0.1:8089\n", "url")
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "http://100.64.0.1:8089"
