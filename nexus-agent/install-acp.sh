#!/usr/bin/env bash
# Install the ACP adapters and the Node.js runtime they need.
#   deploy/install-acp.sh [target-dir]
# Hub default:   ~/claude-web/acp
# Agent default: ~/.config/nexus-agent/acp  (run it with AGENT=1)
set -euo pipefail
if [ -n "${1:-}" ]; then TARGET="$1"
elif [ -n "${AGENT:-}" ]; then TARGET="$HOME/.config/nexus-agent/acp"
else TARGET="$HOME/claude-web/acp"; fi
command -v npm >/dev/null || { echo "npm is required (install Node.js/npm first)"; exit 1; }
mkdir -p "$TARGET"
cd "$TARGET"
[ -f package.json ] || npm init -y >/dev/null
# "node" installs a private Node.js 22 build here; the adapters need it and the system one may be older.
npm install node@22 @agentclientprotocol/claude-agent-acp @agentclientprotocol/codex-acp
echo "Installed in $TARGET"
echo "Claude and Codex use your existing 'claude' / 'codex' login. OpenCode, Gemini and Antigravity (agy) need their own CLI installed."
