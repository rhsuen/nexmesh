"""Settings for acp.py on a remote machine (the hub reads backend/config.py instead).

Every value can be overridden with an environment variable. The Node.js runtime and the
adapters are installed by nexus-agent/install-acp.sh into ~/.config/nexus-agent/acp.
"""
import os
import shutil

HOME = os.path.expanduser("~")
DATA_DIR = os.environ.get("AGENT_DATA_DIR", os.path.join(HOME, ".config", "nexus-agent"))
os.makedirs(DATA_DIR, mode=0o700, exist_ok=True)


def _find_bin(name: str, env_name: str) -> str:
    explicit = os.environ.get(env_name)
    if explicit:
        return os.path.expanduser(explicit)
    local = os.path.join(HOME, ".local", "bin", name)
    if os.path.exists(local):
        return local
    return shutil.which(name) or local


CLAUDE_BIN = _find_bin("claude", "CLAUDE_BIN")
CODEX_BIN = _find_bin("codex", "CODEX_BIN")
OPENCODE_BIN = _find_bin("opencode", "OPENCODE_BIN")
GEMINI_BIN = _find_bin("gemini", "GEMINI_BIN")
AGY_BIN = _find_bin("agy", "AGY_BIN")   # Antigravity CLI

_ACP_DIR = os.path.join(DATA_DIR, "acp")
_MODULES = os.path.join(_ACP_DIR, "node_modules", "@agentclientprotocol")
ACP_NODE = os.environ.get("NEXUS_ACP_NODE") or os.path.join(_ACP_DIR, "node_modules", "node", "bin", "node")
ACP_ADAPTER = os.environ.get("NEXUS_ACP_ADAPTER") or os.path.join(_MODULES, "claude-agent-acp", "dist", "index.js")
ACP_CODEX_ADAPTER = os.environ.get("NEXUS_ACP_CODEX_ADAPTER") or os.path.join(_MODULES, "codex-acp", "dist", "index.js")
USE_ACP = os.environ.get("NEXUS_USE_ACP", "1") != "0"
