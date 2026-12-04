#!/usr/bin/env bash
# Install Nexus on this machine, or update it:
#
#   curl -fsSL https://raw.githubusercontent.com/rhsuen/nexus/main/install.sh | bash
#
# It checks what Nexus needs (Linux with systemd, Python 3.10+, git, Redis, Tailscale), offers to
# install what is missing with apt, gets the code, installs the ACP adapters, and runs Nexus as a
# systemd user service listening on this machine's Tailscale address. Run it again to update.
# Afterwards, `nexus` manages it: nexus status | logs | restart | update | doctor | uninstall.
#
# Or make this machine one more machine of an existing Nexus (its "Add a machine" button gives
# the line). The hub hands out this script and its own code, so no repository is needed:
#
#   curl -fsSL http://<hub>:8089/install.sh | bash -s -- --agent --hub http://<hub>:8089
#
# Settings (environment), all optional:
#   NEXUS_DIR        where the code goes             (default ~/nexus)
#   NEXUS_DATA_DIR   Nexus's data and the adapters    (default ~/.local/share/nexus)
#   NEXUS_PORT       port                             (default 8089; an agent 8001)
#   NEXUS_REPO       git repository                   (default https://github.com/rhsuen/nexus.git)
#   NEXUS_BRANCH     branch                           (default main)
#   NEXUS_YES=1      answer yes to every question (for unattended installs)
# Rarely needed: NEXUS_SERVICE (service name), NEXUS_CONFIG_DIR, NEXUS_BIN_DIR.
#
# Everything runs in main(), so a download that stops halfway runs nothing.

set -euo pipefail

main() {
  local update=0 role=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --update) update=1 ;;
      --agent) role=agent ;;
      --hub) shift; NEXUS_HUB="${1:-}"; role=agent ;;
      --hub=*) NEXUS_HUB="${1#--hub=}"; role=agent ;;
      *) die "Unknown option: $1" ;;
    esac
    shift
  done

  CONFIG_DIR="${NEXUS_CONFIG_DIR:-$HOME/.config/nexus}"
  ENV_FILE="$CONFIG_DIR/nexus.env"
  # an existing install keeps its folders, port and name
  if [ -f "$ENV_FILE" ]; then
    update=1
    load_env "$ENV_FILE"
  fi
  # one Nexus per machine: the hub's machine is already in it as "Local"
  if [ -n "${NEXUS_ROLE:-}" ] && [ -n "$role" ] && [ "$role" != "$NEXUS_ROLE" ]; then
    die "This machine already runs Nexus as its $NEXUS_ROLE ($ENV_FILE). Run 'nexus uninstall' first to change that."
  fi
  ROLE="${role:-${NEXUS_ROLE:-hub}}"
  if [ "$ROLE" = agent ]; then
    NEXUS_HUB="${NEXUS_HUB%/}"
    [ -n "$NEXUS_HUB" ] || die "Say which Nexus this machine joins: --hub http://<hub>:8089"
    NEXUS_DATA_DIR="${NEXUS_DATA_DIR:-$HOME/.local/share/nexus-agent}"
    NEXUS_PORT="${NEXUS_PORT:-8001}"
    NEXUS_SERVICE="${NEXUS_SERVICE:-nexus-agent}"
  fi
  NEXUS_DIR="${NEXUS_DIR:-$HOME/nexus}"
  NEXUS_DATA_DIR="${NEXUS_DATA_DIR:-$HOME/.local/share/nexus}"
  NEXUS_PORT="${NEXUS_PORT:-8089}"
  NEXUS_SERVICE="${NEXUS_SERVICE:-nexus}"
  NEXUS_REPO="${NEXUS_REPO:-https://github.com/rhsuen/nexus.git}"
  NEXUS_BRANCH="${NEXUS_BRANCH:-main}"
  NEXUS_BIN_DIR="${NEXUS_BIN_DIR:-$HOME/.local/bin}"
  BIN_DIR="$NEXUS_BIN_DIR"
  UNIT_DIR="$HOME/.config/systemd/user"

  title "$([ "$ROLE" = agent ] && echo "Nexus: adding this machine to $NEXUS_HUB" || echo "Nexus installer")"
  check_system
  check_packages
  check_tailscale
  if [ "$ROLE" = agent ]; then
    check_hub
    get_code_from_hub
  else
    get_code
  fi
  install_python
  step "Installing the agent adapters (Node.js 22, Claude and Codex ACP)"
  bash "$NEXUS_DIR/deploy/install-acp.sh" "$NEXUS_DATA_DIR/acp" 2>&1 | indent
  write_config
  install_service
  install_command
  wait_until_up
  summary "$update"
}

# ── Output ───────────────────────────────────────────────────────────────────

if [ -t 1 ]; then B=$'\e[1m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; D=$'\e[2m'; N=$'\e[0m'
else B=""; G=""; Y=""; R=""; D=""; N=""; fi
title() { printf '\n%s%s%s\n' "$B" "$1" "$N"; }
step()  { printf '\n%s==>%s %s\n' "$B" "$N" "$1"; }
ok()    { printf '  %s✓%s %s\n' "$G" "$N" "$1"; }
warn()  { printf '  %s!%s %s\n' "$Y" "$N" "$1"; }
die()   { printf '\n%sError:%s %s\n' "$R" "$N" "$1" >&2; exit 1; }
indent() { sed -u "s/^/    ${D}/; s/\$/${N}/"; }

# Questions are read from the terminal, which still works under `curl ... | bash`.
ask() {
  local answer
  if [ "${NEXUS_YES:-}" = "1" ]; then return 0; fi
  if ! { : </dev/tty; } 2>/dev/null; then
    die "$1 Run the installer in a terminal, or set NEXUS_YES=1 to answer yes."
  fi
  printf '  %s?%s %s [Y/n] ' "$Y" "$N" "$1"
  read -r answer </dev/tty || answer=n
  case "$answer" in ""|y|Y|yes|Yes) return 0 ;; *) return 1 ;; esac
}

load_env() {   # KEY=VALUE lines only; never run the file
  local key value
  while IFS='=' read -r key value; do
    case "$key" in NEXUS_DIR|NEXUS_DATA_DIR|NEXUS_PORT|NEXUS_SERVICE|NEXUS_REPO|NEXUS_BRANCH|NEXUS_BIN_DIR|NEXUS_ROLE|NEXUS_HUB)
      [ -n "${!key:-}" ] || printf -v "$key" '%s' "$value" ;;
    esac
  done < <(grep -E '^[A-Z_]+=' "$1")
}

# ── Checks ───────────────────────────────────────────────────────────────────

check_system() {
  step "Checking this machine"
  [ "$(uname -s)" = "Linux" ] || die "Nexus runs on Linux."
  [ "$(id -u)" -ne 0 ] || die "Run this as the user Nexus should act for, not as root. Its agents, files and shell are that user's."
  command -v systemctl >/dev/null && systemctl --user show-environment >/dev/null 2>&1 \
    || die "Nexus runs as a systemd user service, and 'systemctl --user' does not work here. Log in as this user directly (not with su), or use a system with systemd."
  ok "Linux with systemd, as $(id -un)"
}

python_ok() { python3 -c 'import sys, ensurepip; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; }

check_packages() {
  local missing=() apt_ok=0 pyver
  command -v apt-get >/dev/null && apt_ok=1
  [ "$ROLE" = agent ] || command -v git >/dev/null || missing+=(git)
  command -v curl >/dev/null || missing+=(curl)
  command -v tar >/dev/null || missing+=(tar)
  if ! command -v python3 >/dev/null; then
    missing+=(python3 python3-venv)
  elif ! python_ok; then
    python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
      || die "Nexus needs Python 3.10 or newer; this machine has $(python3 -V 2>&1)."
    pyver=$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')
    missing+=("python$pyver-venv")
  fi
  if [ "$ROLE" = hub ] && ! redis_ok; then
    command -v redis-server >/dev/null || missing+=(redis-server)
  fi

  if [ ${#missing[@]} -gt 0 ]; then
    [ "$apt_ok" = 1 ] || die "Install these first, then run the installer again: ${missing[*]}"
    if ask "Install ${missing[*]} with apt (needs sudo)?"; then
      sudo apt-get update -qq 2>&1 | indent || true
      sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${missing[@]}" 2>&1 | indent \
        || die "apt could not install ${missing[*]} (see above). Check that this machine can reach its package mirror, then run the installer again."
    else
      die "Nexus needs: ${missing[*]}"
    fi
  fi
  python_ok || die "Python's venv module still does not work. Install python3-venv and try again."
  if [ "$ROLE" = agent ]; then ok "$(python3 -V)"; return 0; fi
  ok "$(python3 -V), $(git --version | cut -d' ' -f1-3)"

  if ! redis_ok; then
    if command -v systemctl >/dev/null && systemctl list-unit-files redis-server.service >/dev/null 2>&1 \
       && ask "Redis is installed but not running. Start it (needs sudo)?"; then
      sudo systemctl enable --now redis-server
    fi
    redis_ok || die "Redis is not answering on localhost:6379. Start it and run the installer again."
  fi
  ok "Redis is running"
}

redis_ok() {
  if command -v redis-cli >/dev/null; then
    [ "$(redis-cli -h 127.0.0.1 ping 2>/dev/null)" = "PONG" ]
  else
    # no client: speak the protocol over bash's /dev/tcp (in a subshell, which keeps bash's
    # own "connection refused" message off the screen)
    ( exec 3<>/dev/tcp/127.0.0.1/6379 || exit 1
      printf 'PING\r\n' >&3
      IFS= read -r -t 2 reply <&3 || true
      [[ "$reply" == "+PONG"* ]] ) 2>/dev/null
  fi
}

check_tailscale() {
  step "Checking Tailscale"
  if ! command -v tailscale >/dev/null; then
    warn "Tailscale decides who may use Nexus, and it is not installed."
    if ask "Install Tailscale with its official script (needs sudo)?"; then
      curl -fsSL https://tailscale.com/install.sh | sh 2>&1 | indent
    else
      die "Install Tailscale (https://tailscale.com/download), sign in with 'sudo tailscale up', then run this again."
    fi
  fi
  TS_IP=$(tailscale ip -4 2>/dev/null | head -1 || true)
  if [ -z "$TS_IP" ]; then
    warn "Tailscale is installed but this machine is not signed in."
    # signing in waits for someone to open a link, so never do it unattended
    if [ "${NEXUS_YES:-}" != "1" ] && ask "Sign in now with 'sudo tailscale up'? It prints a link to open."; then
      sudo tailscale up
      TS_IP=$(tailscale ip -4 2>/dev/null | head -1 || true)
    fi
    [ -n "$TS_IP" ] || die "Sign in with 'sudo tailscale up', then run this again."
  fi
  TS_NAME=$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true)
  ok "Signed in to Tailscale as ${TS_NAME:-this machine} ($TS_IP)"
}

check_hub() {
  step "Checking the hub"
  local reply code
  reply=$(curl -s -m 10 -w '\n%{http_code}' "$NEXUS_HUB/manifest.json" 2>/dev/null || true)
  code=${reply##*$'\n'}
  case "$code" in
    200) grep -q '"Nexus' <<<"$reply" || die "$NEXUS_HUB answers, but it is not Nexus." ;;
    403) die "The hub refused this machine: $(sed -n 's/.*"error": *"\([^"]*\)".*/\1/p' <<<"$reply" | head -1)
       It lets in devices of the Tailscale users it allows. Sign this machine in to Tailscale with
       the same account as the hub, or ask the hub's owner to add your account (NEXUS_ALLOWED_USERS)." ;;
    000|"") die "Cannot reach the hub at $NEXUS_HUB from here. Check the address, and that both machines are on Tailscale." ;;
    *) die "The hub at $NEXUS_HUB answered HTTP $code." ;;
  esac
  ok "Reached the hub at $NEXUS_HUB"
}

# An agent runs the hub's own code, downloaded from it: the same version, with no repository.
get_code_from_hub() {
  step "Getting the code from the hub"
  local tmp new
  if [ -e "$NEXUS_DIR" ] && [ ! -f "$NEXUS_DIR/.nexus-source" ] && [ -n "$(ls -A "$NEXUS_DIR" 2>/dev/null)" ]; then
    die "$NEXUS_DIR already exists and is not a Nexus agent. Set NEXUS_DIR to another folder."
  fi
  tmp=$(mktemp)
  curl -fsS -m 120 -o "$tmp" "$NEXUS_HUB/install/nexus.tar.gz" || { rm -f "$tmp"; die "Could not download the code from the hub."; }
  new="$NEXUS_DIR.new"
  rm -rf "$new" && mkdir -p "$new"
  tar -xzf "$tmp" -C "$new" || { rm -rf "$tmp" "$new"; die "The code from the hub did not unpack."; }
  rm -f "$tmp"
  [ -f "$new/nexus-agent/agent.py" ] || { rm -rf "$new"; die "The hub sent something that is not Nexus."; }
  # keep the installed Python packages; replace everything else
  [ -d "$NEXUS_DIR/.venv" ] && mv "$NEXUS_DIR/.venv" "$new/.venv"
  echo "hub $NEXUS_HUB" > "$new/.nexus-source"
  rm -rf "$NEXUS_DIR.old"
  [ -e "$NEXUS_DIR" ] && mv "$NEXUS_DIR" "$NEXUS_DIR.old"
  mv "$new" "$NEXUS_DIR"
  rm -rf "$NEXUS_DIR.old"
  ok "Version $(cat "$NEXUS_DIR/.nexus-version" 2>/dev/null || echo "?") in $NEXUS_DIR"
}

# ── Install ──────────────────────────────────────────────────────────────────

get_code() {
  step "Getting the code"
  if [ -d "$NEXUS_DIR/.git" ]; then
    git -C "$NEXUS_DIR" fetch --quiet origin "$NEXUS_BRANCH"
    if ! git -C "$NEXUS_DIR" merge --ff-only --quiet FETCH_HEAD 2>/dev/null; then
      die "$NEXUS_DIR has changes of its own, so it cannot be updated. Commit or remove them first."
    fi
    ok "Updated $NEXUS_DIR to $(git -C "$NEXUS_DIR" log -1 --format='%h %s')"
  elif [ -e "$NEXUS_DIR" ] && [ -n "$(ls -A "$NEXUS_DIR" 2>/dev/null)" ]; then
    die "$NEXUS_DIR already exists and is not Nexus. Set NEXUS_DIR to another folder."
  else
    git clone --quiet --branch "$NEXUS_BRANCH" "$NEXUS_REPO" "$NEXUS_DIR"
    ok "Cloned into $NEXUS_DIR"
  fi
}

install_python() {
  step "Installing Python packages"
  [ -x "$NEXUS_DIR/.venv/bin/python" ] || python3 -m venv "$NEXUS_DIR/.venv"
  local reqs="$NEXUS_DIR/requirements.txt"
  [ "$ROLE" = agent ] && reqs="$NEXUS_DIR/nexus-agent/requirements.txt"
  "$NEXUS_DIR/.venv/bin/pip" install --quiet --disable-pip-version-check -r "$reqs" 2>&1 | indent
  ok "Packages installed in $NEXUS_DIR/.venv"
}

write_config() {
  step "Writing the settings"
  mkdir -p "$CONFIG_DIR" "$NEXUS_DATA_DIR"
  chmod 700 "$NEXUS_DATA_DIR"
  local tmp; tmp=$(mktemp)
  {
    echo "# Nexus settings, read by the service and by the 'nexus' command."
    echo "# Change them here, then run: nexus restart. Every setting: $NEXUS_DIR/deploy/README.md"
    echo "NEXUS_HOST=$TS_IP"
    echo "NEXUS_PORT=$NEXUS_PORT"
    echo "NEXUS_DATA_DIR=$NEXUS_DATA_DIR"
    echo "NEXUS_DIR=$NEXUS_DIR"
    echo "NEXUS_SERVICE=$NEXUS_SERVICE"
    echo "NEXUS_REPO=$NEXUS_REPO"
    echo "NEXUS_BRANCH=$NEXUS_BRANCH"
    echo "NEXUS_BIN_DIR=$NEXUS_BIN_DIR"
    echo "NEXUS_ROLE=$ROLE"
    if [ "$ROLE" = agent ]; then
      # what nexus-agent/agent.py reads
      echo "NEXUS_HUB=$NEXUS_HUB"
      echo "HUB_URL=$NEXUS_HUB"
      echo "AGENT_HOST=$TS_IP"
      echo "AGENT_PORT=$NEXUS_PORT"
      echo "AGENT_PUBLIC_URL=http://$TS_IP:$NEXUS_PORT"
      echo "AGENT_DATA_DIR=$NEXUS_DATA_DIR"
    fi
    # keep anything the owner added (NEXUS_ALLOWED_USERS, AGENT_NAME, ...)
    if [ -f "$ENV_FILE" ]; then
      grep -vE '^(# Nexus settings|# Change them here|NEXUS_(HOST|PORT|DATA_DIR|DIR|SERVICE|REPO|BRANCH|BIN_DIR|ROLE|HUB)=|(HUB_URL|AGENT_HOST|AGENT_PORT|AGENT_PUBLIC_URL|AGENT_DATA_DIR)=)' "$ENV_FILE" || true
    fi
  } > "$tmp"
  mv "$tmp" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  ok "$ENV_FILE"
}

agent_path() {
  # the service does not read your shell profile: give it the folders your agent CLIs are in
  local dirs="$HOME/.local/bin" tool dir
  for tool in claude codex opencode gemini agy; do
    dir=$(dirname "$(command -v "$tool" 2>/dev/null || echo /nonexistent/x)")
    [ -d "$dir" ] && case ":$dirs:" in *":$dir:"*) ;; *) dirs="$dirs:$dir" ;; esac
  done
  case ":$dirs:" in *":$HOME/.opencode/bin:"*) ;; *) [ -d "$HOME/.opencode/bin" ] && dirs="$dirs:$HOME/.opencode/bin" ;; esac
  echo "$dirs:/usr/local/bin:/usr/bin:/bin"
}

install_service() {
  step "Setting up the service"
  mkdir -p "$UNIT_DIR"
  cat > "$UNIT_DIR/$NEXUS_SERVICE.service" <<EOF
# Written by the Nexus installer; running it again replaces this file.
[Unit]
Description=$([ "$ROLE" = agent ] && echo "Nexus agent (this machine in the Nexus at $NEXUS_HUB)" || echo "Nexus (coding agents in the browser)")
After=network-online.target redis-server.service tailscaled.service
Wants=network-online.target

[Service]
WorkingDirectory=$NEXUS_DIR
EnvironmentFile=$ENV_FILE
Environment=PATH=$(agent_path)
ExecStart=$NEXUS_DIR/.venv/bin/python $([ "$ROLE" = agent ] && echo nexus-agent/agent.py || echo main.py)
Restart=always
RestartSec=5
# a runaway agent must not take the machine down: past these it is slowed, then stopped
MemoryHigh=60%
MemoryMax=75%

[Install]
WantedBy=default.target
EOF
  systemctl --user daemon-reload
  # an older Nexus holds the port; anything else there would answer in its place
  systemctl --user stop "$NEXUS_SERVICE" 2>/dev/null || true
  if (exec 3<>"/dev/tcp/$TS_IP/$NEXUS_PORT") 2>/dev/null; then
    if curl -s -m 3 "http://$TS_IP:$NEXUS_PORT/api/health" 2>/dev/null | grep -q '"node_id"'; then
      die "A Nexus agent set up by hand is already running on port $NEXUS_PORT. Stop it and keep it from starting again (for example: sudo systemctl disable --now <its service>), then run this again."
    fi
    die "Port $NEXUS_PORT is already used by another program on this machine. Choose another, e.g. NEXUS_PORT=$((NEXUS_PORT + 1)), and run the installer again."
  fi
  systemctl --user enable --quiet "$NEXUS_SERVICE"
  systemctl --user restart "$NEXUS_SERVICE"
  ok "Service $NEXUS_SERVICE started"
  if [ "$(loginctl show-user "$(id -un)" -p Linger --value 2>/dev/null)" != "yes" ]; then
    if loginctl enable-linger "$(id -un)" 2>/dev/null || sudo loginctl enable-linger "$(id -un)"; then
      ok "Nexus keeps running after you log out"
    else
      warn "Could not turn on lingering: Nexus stops when you log out. Fix: sudo loginctl enable-linger $(id -un)"
    fi
  fi
}

install_command() {
  mkdir -p "$BIN_DIR"
  ln -sf "$NEXUS_DIR/deploy/nexus" "$BIN_DIR/nexus"
  ok "Command installed: $BIN_DIR/nexus"
  case ":$PATH:" in *":$BIN_DIR:"*) ;; *) warn "$BIN_DIR is not in your PATH; add it to use 'nexus'." ;; esac
}

wait_until_up() {
  if [ "$ROLE" = agent ]; then wait_until_joined; return; fi
  for _ in $(seq 1 40); do
    # its own app manifest, so another program on the port does not count
    if curl -sf "http://$TS_IP:$NEXUS_PORT/manifest.json" 2>/dev/null | grep -q '"Nexus'; then
      ok "Nexus is answering"; return 0
    fi
    sleep 0.5
  done
  journalctl --user -u "$NEXUS_SERVICE" -n 20 --no-pager 2>/dev/null | indent || true
  die "Nexus did not start. See the log above, or run: nexus logs"
}

# The agent registers itself with the hub when it starts; see that it is listed there.
wait_until_joined() {
  local url="http://$TS_IP:$NEXUS_PORT" up=0
  for _ in $(seq 1 40); do
    curl -sf "$url/api/health" 2>/dev/null | grep -q '"node_id"' && { up=1; break; }
    sleep 0.5
  done
  if [ "$up" != 1 ]; then
    journalctl --user -u "$NEXUS_SERVICE" -n 20 --no-pager 2>/dev/null | indent || true
    die "The agent did not start. See the log above, or run: nexus logs"
  fi
  ok "The agent is running at $url"
  for _ in $(seq 1 40); do
    if curl -sf "$NEXUS_HUB/api/nodes" 2>/dev/null | python3 -c '
import json, sys
url = sys.argv[1]
nodes = json.load(sys.stdin).get("nodes", [])
sys.exit(0 if any(n.get("url", "").rstrip("/") == url and n.get("status") == "online" for n in nodes) else 1)' "$url"; then
      ok "Joined the Nexus at $NEXUS_HUB"; return 0
    fi
    sleep 1
  done
  journalctl --user -u "$NEXUS_SERVICE" -n 20 --no-pager 2>/dev/null | indent || true
  die "The agent runs, but the hub has not listed it. The hub must be able to reach $url (both on Tailscale)."
}

summary() {
  local tool found=() missing=()
  for tool in claude codex opencode gemini agy; do
    if command -v "$tool" >/dev/null || [ -x "$HOME/.local/bin/$tool" ]; then found+=("$tool"); else missing+=("$tool"); fi
  done
  if [ "$ROLE" = agent ]; then
    title "${G}This machine is $([ "$1" = 1 ] && echo "updated in" || echo "now part of") your Nexus.${N}"
    echo
    echo "  In Nexus ($NEXUS_HUB), choose ${B}$(hostname)${N} when you open a project."
    if [ ${#found[@]} -gt 0 ]; then echo "  Agents found here: ${found[*]}"
    else echo "  ${Y}No agent CLI found here.${N} Install one (claude, codex, opencode, gemini, agy), then: nexus restart"; fi
    echo
    echo "  Manage it with: nexus status | logs | update | doctor | uninstall"
    echo
    return 0
  fi
  title "${G}Nexus is $([ "$1" = 1 ] && echo updated || echo installed).${N}"
  echo
  echo "  Open it on any of your devices signed in to Tailscale:"
  [ -n "${TS_NAME:-}" ] && echo "    ${B}http://$TS_NAME:$NEXUS_PORT${N}"
  echo "    ${B}http://$TS_IP:$NEXUS_PORT${N}"
  echo
  if [ ${#found[@]} -gt 0 ]; then
    echo "  Agents found: ${found[*]}"
    echo "  Claude Code, Codex and Antigravity can be signed in to from the page."
  else
    echo "  ${Y}No agent CLI found.${N} Install at least one (claude, codex, opencode, gemini, agy),"
    echo "  then run: nexus restart"
  fi
  echo
  echo "  Manage it with: nexus status | logs | restart | update | doctor | uninstall"
  echo "  Only you (your Tailscale account) can use it. To let others in, see $NEXUS_DIR/README.md"
  echo
}

main "$@"
