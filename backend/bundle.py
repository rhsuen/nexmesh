"""The hub hands out its own code, so a machine that joins it runs the same version:

    curl -fsSL https://raw.githubusercontent.com/rhsuen/nexmesh/main/install.sh | bash -s -- --hub http://<hub>:8089

The installer comes from GitHub, so it can set up Tailscale first. /install/nexmesh.tar.gz is the
code an agent runs (backend/, agent/, deploy/ and the installer), from this very checkout, so the
agent always runs the hub's version. /install.sh is the hub's copy of the installer, which
`nexmesh update` on an agent uses for the same reason.

Both are behind the hub's Tailscale check like everything else: only devices of the users the hub
allows can fetch them.
"""
import hashlib
import io
import os
import tarfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INCLUDE = ["backend", "agent", "deploy", "install.sh", "requirements.txt", "LICENSE", "README.md"]
_SKIP_DIRS = {"__pycache__", ".venv", "node_modules", ".pytest_cache"}
_SKIP_SUFFIX = (".pyc", ".pyo", ".tar.gz")

_cache: dict = {"key": None, "data": b"", "version": ""}


def _files():
    for item in INCLUDE:
        path = os.path.join(ROOT, item)
        if os.path.isfile(path):
            yield item
            continue
        for dirpath, dirnames, filenames in os.walk(path):
            dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not d.startswith("."))
            for name in sorted(filenames):
                if name.endswith(_SKIP_SUFFIX) or name in (".env",):
                    continue
                yield os.path.relpath(os.path.join(dirpath, name), ROOT)


def _key(files: list) -> tuple:
    return tuple((f, os.stat(os.path.join(ROOT, f)).st_mtime_ns) for f in files)


def bundle() -> tuple[bytes, str]:
    """(tar.gz of the agent's code, its version: a hash of the contents). Rebuilt when a file changes."""
    files = list(_files())
    key = _key(files)
    if key != _cache["key"]:
        digest = hashlib.sha256()
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as tar:
            for rel in files:
                full = os.path.join(ROOT, rel)
                with open(full, "rb") as f:
                    data = f.read()
                digest.update(rel.encode() + b"\0" + data)
                info = tarfile.TarInfo(rel)
                info.size = len(data)
                info.mode = os.stat(full).st_mode & 0o755 | 0o644
                info.mtime = int(time.time())
                tar.addfile(info, io.BytesIO(data))
            version = digest.hexdigest()[:12]
            # the agent reads this to know which version it runs
            data = version.encode() + b"\n"
            info = tarfile.TarInfo(".nexmesh-version")
            info.size = len(data)
            info.mtime = int(time.time())
            tar.addfile(info, io.BytesIO(data))
        _cache.update(key=key, data=buf.getvalue(), version=version)
    return _cache["data"], _cache["version"]


def installer() -> bytes:
    with open(os.path.join(ROOT, "install.sh"), "rb") as f:
        return f.read()
