"""Both the hub (main.py) and the remote agent (agent/agent.py) must offer the same
machine API: files, git, sessions, sign-in and the terminal. The `machine` fixture runs a test
against each of them.

Everything runs inside a throwaway home folder: HOME is pointed at it before either app is
imported, so nothing touches the real one.
"""
import importlib.util
import os
import signal
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOME = os.path.realpath(tempfile.mkdtemp(prefix="nexmesh-test-home-"))
TOKEN = "test-agent-token"

os.environ.update({
    "HOME": HOME,
    "NEXMESH_HOME": HOME,
    "NEXMESH_WORKDIR": HOME,
    "NEXMESH_DATA_DIR": os.path.join(HOME, ".nexmesh-hub"),
    "AGENT_DATA_DIR": os.path.join(HOME, ".nexmesh-agent"),
    "AGENT_TOKEN": TOKEN,
    "NEXMESH_USE_ACP": "0",            # no coding tools: the tests never start one
    "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
    "SHELL": "/bin/bash",
    "NEXMESH_REDIS_URL": "redis://localhost:6379/15",   # an empty database, never the live one
})
for name in ("HUB_URL", "AGENT_PUBLIC_URL"):
    os.environ.pop(name, None)
os.chdir(ROOT)                        # the hub serves templates/ and static/ from here
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient  # noqa: E402


def _load_agent():
    path = os.path.join(ROOT, "agent", "agent.py")
    sys.path.insert(0, os.path.dirname(path))
    spec = importlib.util.spec_from_file_location("nexus_agent_app", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def home():
    return HOME


@pytest.fixture(scope="session")
def hub_app():
    import main
    return main.app


@pytest.fixture(scope="session")
def agent_module():
    return _load_agent()


@pytest.fixture(scope="session")
def hub(hub_app):
    # from this machine itself, which the Tailscale check lets in
    with TestClient(hub_app, client=("127.0.0.1", 50000)) as client:   # one event loop for the session
        yield client


@pytest.fixture(scope="session")
def agent(agent_module):
    with TestClient(agent_module.app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client


@pytest.fixture(params=["hub", "agent"])
def machine(request):
    return request.getfixturevalue(request.param)


@pytest.fixture
def workdir(home):
    """A fresh folder under the test home for one test."""
    path = tempfile.mkdtemp(dir=home, prefix="t-")
    return path


def pytest_sessionfinish(session, exitstatus):
    # terminals opened by the tests keep running by design; stop them
    subprocess.run(["pkill", "-TERM", "-P", str(os.getpid())], check=False)
    subprocess.run(["rm", "-rf", HOME], check=False)
    subprocess.run(["redis-cli", "-n", "15", "flushdb"], check=False, capture_output=True)
