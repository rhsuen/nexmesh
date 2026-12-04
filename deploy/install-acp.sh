#!/usr/bin/env bash
# Install the ACP adapters and the Node.js 22 they run on.
#   deploy/install-acp.sh [target-dir]
# Hub default:   ~/.local/share/nexmesh/acp  (the installer passes its own data folder)
# Agent default: ~/.config/nexmesh-agent/acp  (run it with AGENT=1)
#
# The adapters need Node.js 22, which the system may not have. npm installs a private copy next to
# them (the "node" package). When there is no npm at all, the official Node.js 22 build is
# downloaded first, checked against nodejs.org's SHA-256 list, and used only to run that npm.
set -euo pipefail
if [ -n "${1:-}" ]; then TARGET="$1"
elif [ -n "${AGENT:-}" ]; then TARGET="$HOME/.config/nexmesh-agent/acp"
else TARGET="$HOME/.local/share/nexmesh/acp"; fi
ADAPTERS=(@agentclientprotocol/claude-agent-acp @agentclientprotocol/codex-acp)

mkdir -p "$TARGET"
cd "$TARGET"

bootstrap_node() {
  local arch base sums line file sum tmp
  case "$(uname -m)" in
    x86_64|amd64) arch=x64 ;;
    aarch64|arm64) arch=arm64 ;;
    *) echo "No Node.js build for $(uname -m); install npm yourself and run this again." >&2; exit 1 ;;
  esac
  base="https://nodejs.org/dist/latest-v22.x"
  echo "npm not found: downloading Node.js 22 ($arch) from nodejs.org"
  sums=$(curl -fsSL "$base/SHASUMS256.txt")
  line=$(grep -E "  node-v[0-9.]+-linux-$arch\.tar\.gz$" <<<"$sums" | head -1)
  [ -n "$line" ] || { echo "Could not find the Node.js 22 build for $arch." >&2; exit 1; }
  sum=${line%% *}; file=${line##* }
  tmp=$(mktemp -d)
  curl -fsSL -o "$tmp/$file" "$base/$file"
  echo "$sum  $tmp/$file" | sha256sum -c --quiet - || { rm -rf "$tmp"; echo "Download did not match its checksum." >&2; exit 1; }
  rm -rf .bootstrap-node && mkdir .bootstrap-node
  tar -xzf "$tmp/$file" -C .bootstrap-node --strip-components=1
  rm -rf "$tmp"
}

if command -v npm >/dev/null; then
  NPM=npm
else
  bootstrap_node
  export PATH="$TARGET/.bootstrap-node/bin:$PATH"
  NPM="$TARGET/.bootstrap-node/bin/npm"
fi

[ -f package.json ] || "$NPM" init -y >/dev/null
"$NPM" install --no-audit --no-fund --loglevel=error node@22 "${ADAPTERS[@]}"
# the downloaded Node.js was only needed to run npm: the adapters use their own copy
rm -rf .bootstrap-node
echo "Installed the ACP adapters in $TARGET"
