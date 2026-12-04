#!/usr/bin/env bash
# Install the ACP adapters NexMesh needs, and the Node.js 22 they run on.
#   ADAPTERS="claude codex" deploy/install-acp.sh [target-dir]
# ADAPTERS: which to have, of claude and codex (default: both). Any other installed one is removed;
# "none" removes them all. OpenCode, Gemini and Antigravity speak ACP themselves and need none.
# Hub default target:   ~/.local/share/nexmesh/acp  (the installer passes its own data folder)
# Agent default target: ~/.config/nexmesh-agent/acp  (run it with AGENT=1)
#
# The adapters need Node.js 22, which the system may not have. npm installs a private copy next to
# them (the "node" package). When there is no npm at all, the official Node.js 22 build is
# downloaded first, checked against nodejs.org's SHA-256 list, and used only to run that npm.
set -euo pipefail
if [ -n "${1:-}" ]; then TARGET="$1"
elif [ -n "${AGENT:-}" ]; then TARGET="$HOME/.config/nexmesh-agent/acp"
else TARGET="$HOME/.local/share/nexmesh/acp"; fi

declare -A PACKAGE=([claude]=@agentclientprotocol/claude-agent-acp [codex]=@agentclientprotocol/codex-acp)
want=()
for name in ${ADAPTERS-claude codex}; do
  name=${name//,/}
  case "$name" in
    claude|codex) want+=("$name") ;;
    none|"") ;;
    *) echo "Unknown adapter: $name (claude or codex)" >&2; exit 1 ;;
  esac
done

mkdir -p "$TARGET"
cd "$TARGET"

# none wanted: take away what an earlier install put here, Node.js included
if [ ${#want[@]} -eq 0 ]; then
  rm -rf node_modules package.json package-lock.json .bootstrap-node
  echo "No ACP adapters: Claude and Codex are left out."
  exit 0
fi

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
packages=()
for name in "${want[@]}"; do packages+=("${PACKAGE[$name]}"); done
"$NPM" install --no-audit --no-fund --loglevel=error node@22 "${packages[@]}"

# the ones no longer wanted
for name in "${!PACKAGE[@]}"; do
  case " ${want[*]} " in *" $name "*) continue ;; esac
  if [ -d "node_modules/${PACKAGE[$name]}" ]; then
    "$NPM" uninstall --no-audit --no-fund --loglevel=error "${PACKAGE[$name]}"
    echo "Removed the $name adapter."
  fi
done

# npm installs the Claude SDK's build for both C libraries (glibc and musl); a machine uses one,
# and each is close to 400 MB
if ldd --version 2>&1 | grep -qiE 'glibc|gnu libc'; then
  rm -rf node_modules/@anthropic-ai/claude-agent-sdk-linux-*-musl
fi

# the downloaded Node.js was only needed to run npm: the adapters use their own copy
rm -rf .bootstrap-node
echo "Installed the ACP adapters in $TARGET: ${want[*]}"
