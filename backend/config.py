"""Runtime configuration for the NexMesh hub.

Every value can be overridden with an environment variable. Defaults are
derived from the current user's home directory, so nothing is tied to a
specific machine or account.

Environment variables:
    NEXMESH_HOME                  home directory (default: current user's home)
    NEXMESH_DATA_DIR              database, push files and the ACP adapters (default: ~/.local/share/nexmesh)
    NEXMESH_WORKDIR               default working directory (default: home)
    NEXMESH_CLAUDE_BIN            path to the claude CLI (the ACP adapter runs it)
    NEXMESH_ACP_NODE              Node.js 22+ binary used to run the ACP adapter
    NEXMESH_ACP_ADAPTER           path to the claude-agent-acp entry (dist/index.js)
    NEXMESH_ACP_CODEX_ADAPTER     path to the codex-acp entry
    NEXMESH_ACP_SUGGESTIONS       1 = let the agent predict your next message (one extra model request per turn)
    NEXMESH_CODEX_BIN             path to the codex CLI (used for its login command)
    NEXMESH_OPENCODE_BIN          path to the opencode CLI
    NEXMESH_GEMINI_BIN            path to the gemini CLI
    NEXMESH_AGY_BIN               path to the Antigravity CLI (agy)
    NEXMESH_USE_ACP               set to 0 to turn the ACP adapters off
    NEXMESH_VAPID_SUBJECT         contact for push services: mailto:you@example.com, or https://example.com (no path)
    NEXMESH_REDIS_URL             redis url (default: redis://localhost:6379)
    NEXMESH_HOST                  bind address (default: 127.0.0.1)
    NEXMESH_PORT                  bind port (default: 8089)
"""
import os
import re
import shutil


def _path(value: str) -> str:
    return os.path.expanduser(value)


HOME = _path(os.environ.get("NEXMESH_HOME") or "~")

# Paths below the home directory are the only ones the file browser serves.
HOME_PREFIX = HOME
DEFAULT_WORKDIR = _path(os.environ.get("NEXMESH_WORKDIR") or HOME)

DATA_DIR = _path(os.environ.get("NEXMESH_DATA_DIR") or os.path.join(HOME, ".local", "share", "nexmesh"))
os.makedirs(DATA_DIR, mode=0o700, exist_ok=True)  # first run: the folder does not exist yet
DB_PATH = os.path.join(DATA_DIR, "nexmesh.db")
# NexMesh was called Nexus: take over its database (and SQLite's side files) once
if not os.path.exists(DB_PATH) and os.path.exists(os.path.join(DATA_DIR, "nexus.db")):
    for _suffix in ("", "-wal", "-shm"):
        if os.path.exists(os.path.join(DATA_DIR, "nexus.db" + _suffix)):
            os.rename(os.path.join(DATA_DIR, "nexus.db" + _suffix), DB_PATH + _suffix)
# Push services ask for a way to reach whoever sends to them: a mailto: address, or an https:// host with no
# path (the signing library turns anything else away, and so does Apple). Nobody's own address is sent by
# default.
VAPID_SUBJECT = os.environ.get("NEXMESH_VAPID_SUBJECT", "").strip()
if not re.match(r"^(mailto:[^\s@]+@[\w.-]+\.[\w.-]+|https://[\w-]+(\.[\w-]+)+)$", VAPID_SUBJECT, re.IGNORECASE):
    VAPID_SUBJECT = "https://github.com"
VAPID_PRIVATE_KEY = os.path.join(DATA_DIR, "vapid_private.pem")
VAPID_PUBLIC_KEY_FILE = os.path.join(DATA_DIR, "vapid_public.txt")
PUSH_SUBS_FILE = os.path.join(DATA_DIR, "push_subscriptions.json")


def _find_bin(name: str, env_name: str) -> str:
    explicit = os.environ.get(env_name)
    if explicit:
        return _path(explicit)
    local = os.path.join(HOME, ".local", "bin", name)
    if os.path.exists(local):
        return local
    return shutil.which(name) or local


CLAUDE_BIN = _find_bin("claude", "NEXMESH_CLAUDE_BIN")

REDIS_URL = os.environ.get("NEXMESH_REDIS_URL") or "redis://localhost:6379"

# Tailscale decides who may use the hub (backend/auth.py); set this to the machine's Tailscale IP.
HOST = os.environ.get("NEXMESH_HOST") or "127.0.0.1"
PORT = int(os.environ.get("NEXMESH_PORT") or 8089)

# ACP: the Claude adapter is installed under DATA_DIR/acp by default.
_ACP_DIR = os.path.join(DATA_DIR, "acp")
ACP_NODE = _path(os.environ.get("NEXMESH_ACP_NODE") or os.path.join(_ACP_DIR, "node_modules", "node", "bin", "node"))
ACP_ADAPTER = _path(
    os.environ.get("NEXMESH_ACP_ADAPTER")
    or os.path.join(_ACP_DIR, "node_modules", "@agentclientprotocol", "claude-agent-acp", "dist", "index.js")
)
USE_ACP = os.environ.get("NEXMESH_USE_ACP", "1") != "0"
_ACP_MODULES = os.path.join(_ACP_DIR, "node_modules", "@agentclientprotocol")
ACP_CODEX_ADAPTER = _path(
    os.environ.get("NEXMESH_ACP_CODEX_ADAPTER") or os.path.join(_ACP_MODULES, "codex-acp", "dist", "index.js"))
CODEX_BIN = _find_bin("codex", "NEXMESH_CODEX_BIN")
OPENCODE_BIN = _find_bin("opencode", "NEXMESH_OPENCODE_BIN")
if not os.path.exists(OPENCODE_BIN):
    _oc = os.path.join(HOME, ".opencode", "bin", "opencode")
    OPENCODE_BIN = _oc if os.path.exists(_oc) else OPENCODE_BIN
GEMINI_BIN = _find_bin("gemini", "NEXMESH_GEMINI_BIN")
AGY_BIN = _find_bin("agy", "NEXMESH_AGY_BIN")   # Antigravity CLI; its installer puts it in ~/.local/bin
