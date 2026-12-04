#!/usr/bin/env bash
# Install NexMesh on this machine, or update it. The same line on every computer:
#
#   curl -fsSL https://raw.githubusercontent.com/rhsuen/nexmesh/main/install.sh | bash
#
# First it makes sure Tailscale is installed and signed in (it decides who may use NexMesh, and
# carries all traffic). Then it looks for a NexMesh on your tailnet and asks what this machine
# should be:
#   - the hub: the web app you open, from any device (the first machine), or
#   - one more machine of a hub it found: the hub can then run agents and open files there.
# It checks the rest (Linux with systemd, Python 3.10+, and for a hub git and Redis), offers to
# install what is missing with apt, and runs NexMesh as a systemd user service on this machine's
# Tailscale address. Afterwards `nexmesh` manages it: status | logs | restart | update | doctor | uninstall.
#
# Options: --hub URL  join that hub without asking (the "Add a machine" button gives this line)
#          --role hub set this machine up as a hub without asking
#          --adapters claude,codex | claude | codex | none
#                     which ACP adapters to install (Claude Code and Codex need one, about 400 MB
#                     each; OpenCode, Gemini and Antigravity need none). Asked when not given.
# A machine that joins a hub gets the hub's own code from it, so both always run the same version.
#
# Settings (environment), all optional:
#   NEXMESH_DIR        where the code goes             (default ~/nexmesh)
#   NEXMESH_DATA_DIR   NexMesh's data and the adapters    (default ~/.local/share/nexmesh)
#   NEXMESH_PORT       port                             (default 8089; an agent 8001)
#   NEXMESH_REPO       git repository                   (default https://github.com/rhsuen/nexmesh.git)
#   NEXMESH_BRANCH     branch                           (default main)
#   NEXMESH_YES=1      answer yes to every question (for unattended installs)
# Rarely needed: NEXMESH_SERVICE (service name), NEXMESH_CONFIG_DIR, NEXMESH_BIN_DIR.
#
# Everything runs in main(), so a download that stops halfway runs nothing.

set -euo pipefail

main() {
  local update=0 role="" adapters=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --update) update=1 ;;
      --agent) role=agent ;;
      --hub) shift; NEXMESH_HUB="${1:-}"; role=agent ;;
      --hub=*) NEXMESH_HUB="${1#--hub=}"; role=agent ;;
      --role) shift; role="${1:-}" ;;
      --role=*) role="${1#--role=}" ;;
      --adapters) shift; adapters="${1:-}" ;;
      --adapters=*) adapters="${1#--adapters=}" ;;
      *) die "Unknown option: $1" ;;
    esac
    shift
  done

  CONFIG_DIR="${NEXMESH_CONFIG_DIR:-$HOME/.config/nexmesh}"
  ENV_FILE="$CONFIG_DIR/nexmesh.env"
  # an existing install keeps its folders, port and name
  if [ -f "$ENV_FILE" ]; then
    update=1
    load_env "$ENV_FILE"
  fi
  # one NexMesh per machine: the hub's machine is already in it as "Local"
  if [ -n "${NEXMESH_ROLE:-}" ] && [ -n "$role" ] && [ "$role" != "$NEXMESH_ROLE" ]; then
    die "This machine already runs NexMesh as its $NEXMESH_ROLE ($ENV_FILE). Run 'nexmesh uninstall' first to change that."
  fi
  case "$role" in ""|hub|agent) ;; *) die "--role is hub or agent." ;; esac
  ROLE="${role:-${NEXMESH_ROLE:-}}"

  title "NexMesh installer"
  check_system
  # Tailscale first, whatever this machine becomes: without it nothing else can reach anything
  check_tailscale
  [ -n "$ROLE" ] || choose_role
  if [ "$ROLE" = agent ]; then
    NEXMESH_HUB="${NEXMESH_HUB:-}"
    NEXMESH_HUB="${NEXMESH_HUB%/}"
    [ -n "$NEXMESH_HUB" ] || die "Say which NexMesh this machine joins: --hub http://<hub>:8089"
    NEXMESH_DATA_DIR="${NEXMESH_DATA_DIR:-$HOME/.local/share/nexmesh-agent}"
    NEXMESH_PORT="${NEXMESH_PORT:-8001}"
    NEXMESH_SERVICE="${NEXMESH_SERVICE:-nexmesh-agent}"
  fi
  NEXMESH_DIR="${NEXMESH_DIR:-$HOME/nexmesh}"
  NEXMESH_DATA_DIR="${NEXMESH_DATA_DIR:-$HOME/.local/share/nexmesh}"
  NEXMESH_PORT="${NEXMESH_PORT:-8089}"
  NEXMESH_SERVICE="${NEXMESH_SERVICE:-nexmesh}"
  NEXMESH_REPO="${NEXMESH_REPO:-https://github.com/rhsuen/nexmesh.git}"
  NEXMESH_BRANCH="${NEXMESH_BRANCH:-main}"
  NEXMESH_BIN_DIR="${NEXMESH_BIN_DIR:-$HOME/.local/bin}"
  BIN_DIR="$NEXMESH_BIN_DIR"
  UNIT_DIR="$HOME/.config/systemd/user"

  check_packages
  choose_adapters "$adapters"
  if [ "$ROLE" = agent ]; then
    check_hub
    get_code_from_hub
  else
    get_code
  fi
  install_python
  if [ "$NEXMESH_ADAPTERS" = none ]; then
    step "No ACP adapters to install"
  else
    step "Installing the ACP adapters: ${NEXMESH_ADAPTERS//,/ and } (with a private Node.js 22)"
  fi
  ADAPTERS="${NEXMESH_ADAPTERS//,/ }" bash "$NEXMESH_DIR/deploy/install-acp.sh" "$NEXMESH_DATA_DIR/acp" 2>&1 | indent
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
  if [ "${NEXMESH_YES:-}" = "1" ]; then return 0; fi
  if ! { : </dev/tty; } 2>/dev/null; then
    die "$1 Run the installer in a terminal, or set NEXMESH_YES=1 to answer yes."
  fi
  printf '  %s?%s %s [Y/n] ' "$Y" "$N" "$1"
  read -r answer </dev/tty || answer=n
  case "$answer" in ""|y|Y|yes|Yes) return 0 ;; *) return 1 ;; esac
}

# What NexMesh itself installs on the system, so `nexmesh uninstall` can offer to take it away again
# and leave alone what was there before. One "apt <package>", "tailscale" or "linger" per line.
record_installed() {
  mkdir -p "$CONFIG_DIR"
  grep -qxF "$1" "$CONFIG_DIR/installed-by-nexmesh" 2>/dev/null || echo "$1" >> "$CONFIG_DIR/installed-by-nexmesh"
}

load_env() {   # KEY=VALUE lines only; never run the file
  local key value
  while IFS='=' read -r key value; do
    case "$key" in NEXMESH_DIR|NEXMESH_DATA_DIR|NEXMESH_PORT|NEXMESH_SERVICE|NEXMESH_REPO|NEXMESH_BRANCH|NEXMESH_BIN_DIR|NEXMESH_ROLE|NEXMESH_HUB|NEXMESH_ADAPTERS)
      [ -n "${!key:-}" ] || printf -v "$key" '%s' "$value" ;;
    esac
  done < <(grep -E '^[A-Z_]+=' "$1")
}

# ── Checks ───────────────────────────────────────────────────────────────────

check_system() {
  step "Checking this machine"
  [ "$(uname -s)" = "Linux" ] || die "NexMesh runs on Linux."
  [ "$(id -u)" -ne 0 ] || die "Run this as the user NexMesh should act for, not as root. Its agents, files and shell are that user's."
  command -v systemctl >/dev/null && systemctl --user show-environment >/dev/null 2>&1 \
    || die "NexMesh runs as a systemd user service, and 'systemctl --user' does not work here. Log in as this user directly (not with su), or use a system with systemd."
  ok "Linux with systemd, as $(id -un)"
}

python_ok() { python3 -c 'import sys, ensurepip; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; }

check_packages() {
  local missing=() apt_ok=0 pyver
  step "Checking what NexMesh needs"
  command -v apt-get >/dev/null && apt_ok=1
  [ "$ROLE" = agent ] || command -v git >/dev/null || missing+=(git)
  command -v curl >/dev/null || missing+=(curl)
  command -v tar >/dev/null || missing+=(tar)
  if ! command -v python3 >/dev/null; then
    missing+=(python3 python3-venv)
  elif ! python_ok; then
    python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
      || die "NexMesh needs Python 3.10 or newer; this machine has $(python3 -V 2>&1)."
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
      local pkg; for pkg in "${missing[@]}"; do record_installed "apt $pkg"; done
    else
      die "NexMesh needs: ${missing[*]}"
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
    warn "Tailscale decides who may use NexMesh, and it is not installed."
    if ask "Install Tailscale with its official script (needs sudo)?"; then
      curl -fsSL https://tailscale.com/install.sh | sh 2>&1 | indent
      command -v tailscale >/dev/null && record_installed tailscale
    else
      die "Install Tailscale (https://tailscale.com/download), sign in with 'sudo tailscale up', then run this again."
    fi
  fi
  TS_IP=$(tailscale ip -4 2>/dev/null | head -1 || true)
  if [ -z "$TS_IP" ]; then
    warn "Tailscale is installed but this machine is not signed in."
    # signing in waits for someone to open a link, so never do it unattended
    if [ "${NEXMESH_YES:-}" != "1" ] && ask "Sign in now with 'sudo tailscale up'? It prints a link to open."; then
      sudo tailscale up
      TS_IP=$(tailscale ip -4 2>/dev/null | head -1 || true)
    fi
    [ -n "$TS_IP" ] || die "Sign in with 'sudo tailscale up', then run this again."
  fi
  TS_NAME=$(tailscale status --json 2>/dev/null | grep -m1 -o '"DNSName": *"[^"]*"' | sed 's/.*"\([^"]*\)"$/\1/; s/\.$//' || true)
  ok "Signed in to Tailscale as ${TS_NAME:-this machine} ($TS_IP)"
}

check_hub() {
  step "Checking the hub"
  local reply code
  reply=$(curl -s -m 10 -w '\n%{http_code}' "$NEXMESH_HUB/manifest.json" 2>/dev/null || true)
  code=${reply##*$'\n'}
  case "$code" in
    200) grep -q '"NexMesh' <<<"$reply" || die "$NEXMESH_HUB answers, but it is not NexMesh." ;;
    403) die "The hub refused this machine: $(sed -n 's/.*"error": *"\([^"]*\)".*/\1/p' <<<"$reply" | head -1)
       It lets in devices of the Tailscale users it allows. Sign this machine in to Tailscale with
       the same account as the hub, or ask the hub's owner to add your account (NEXMESH_ALLOWED_USERS)." ;;
    000|"") die "Cannot reach the hub at $NEXMESH_HUB from here. Check the address, and that both machines are on Tailscale." ;;
    *) die "The hub at $NEXMESH_HUB answered HTTP $code." ;;
  esac
  ok "Reached the hub at $NEXMESH_HUB"
}

# An agent runs the hub's own code, downloaded from it: the same version, with no repository.
get_code_from_hub() {
  step "Getting the code from the hub"
  local tmp new
  if [ -e "$NEXMESH_DIR" ] && [ ! -f "$NEXMESH_DIR/.nexmesh-source" ] && [ -n "$(ls -A "$NEXMESH_DIR" 2>/dev/null)" ]; then
    die "$NEXMESH_DIR already exists and is not a NexMesh agent. Set NEXMESH_DIR to another folder."
  fi
  tmp=$(mktemp)
  curl -fsS -m 120 -o "$tmp" "$NEXMESH_HUB/install/nexmesh.tar.gz" || { rm -f "$tmp"; die "Could not download the code from the hub."; }
  new="$NEXMESH_DIR.new"
  rm -rf "$new" && mkdir -p "$new"
  tar -xzf "$tmp" -C "$new" || { rm -rf "$tmp" "$new"; die "The code from the hub did not unpack."; }
  rm -f "$tmp"
  [ -f "$new/agent/agent.py" ] || { rm -rf "$new"; die "The hub sent something that is not NexMesh."; }
  # keep the installed Python packages; replace everything else
  [ -d "$NEXMESH_DIR/.venv" ] && mv "$NEXMESH_DIR/.venv" "$new/.venv"
  echo "hub $NEXMESH_HUB" > "$new/.nexmesh-source"
  rm -rf "$NEXMESH_DIR.old"
  [ -e "$NEXMESH_DIR" ] && mv "$NEXMESH_DIR" "$NEXMESH_DIR.old"
  mv "$new" "$NEXMESH_DIR"
  rm -rf "$NEXMESH_DIR.old"
  ok "Version $(cat "$NEXMESH_DIR/.nexmesh-version" 2>/dev/null || echo "?") in $NEXMESH_DIR"
}

# ── What this machine becomes ────────────────────────────────────────────────

# NexMesh hubs on the tailnet: "url name refused?" lines. Every online peer is asked for the
# hub's web app manifest on the default port, all at once, a second or two each.
find_hubs() {
  local tmp ip name i=0
  tmp=$(mktemp -d)
  while read -r ip name _ _ rest; do
    [ "$ip" = "$TS_IP" ] && continue
    case "$rest" in *offline*) continue ;; esac
    i=$((i + 1))
    ( code=$(curl -s -m 3 -o "$tmp/body.$i" -w '%{http_code}' "http://$ip:8089/manifest.json" 2>/dev/null || true)
      if grep -q 'NexMesh' "$tmp/body.$i" 2>/dev/null; then
        echo "http://$ip:8089 $name $([ "$code" = 403 ] && echo refused || echo ok)" > "$tmp/hub.$i"
      fi ) &
  done < <(tailscale status 2>/dev/null | grep -E '^100\.')
  wait
  cat "$tmp"/hub.* 2>/dev/null || true
  rm -rf "$tmp"
}

# A line typed at the terminal (which still works under `curl ... | bash`).
read_tty() {   # prompt default
  local answer
  printf '  %s?%s %s ' "$Y" "$N" "$1" >/dev/tty
  read -r answer </dev/tty || answer=""
  echo "${answer:-$2}"
}

choose_role() {
  step "Looking for NexMesh on your tailnet"
  local hubs=() line url name state n=0 choice
  while read -r line; do [ -n "$line" ] && hubs+=("$line"); done < <(find_hubs)

  # unattended: never guess which hub to join
  if [ "${NEXMESH_YES:-}" = "1" ] || ! { : </dev/tty; } 2>/dev/null; then
    [ ${#hubs[@]} -gt 0 ] && warn "Found ${#hubs[@]} NexMesh hub(s); to join one instead, run this again with --hub <its address>."
    ROLE=hub; ok "Setting this machine up as a hub"; return 0
  fi

  if [ ${#hubs[@]} -eq 0 ]; then
    ok "None found: this looks like your first machine."
    echo "    1) Set this machine up as your NexMesh hub (open it from any of your devices)"
    echo "    2) Join a hub at another address"
    choice=$(read_tty "Choose [1]:" 1)
    case "$choice" in
      1) ROLE=hub ;;
      2) ROLE=agent; NEXMESH_HUB=$(read_tty "Hub address (for example http://100.64.0.1:8089):" "")
         [ -n "$NEXMESH_HUB" ] || die "No address given." ;;
      *) die "Nothing chosen." ;;
    esac
  else
    echo "    What should this machine be?"
    for line in "${hubs[@]}"; do
      read -r url name state <<<"$line"; n=$((n + 1))
      echo "    $n) Join the NexMesh on $name ($url)$([ "$state" = refused ] && echo "  ${Y}it does not allow this Tailscale account${N}")"
    done
    echo "    $((n + 1))) A new, separate NexMesh hub"
    echo "    $((n + 2))) Join a hub at another address"
    choice=$(read_tty "Choose [1]:" 1)
    if [[ "$choice" =~ ^[0-9]+$ ]] && [ "$choice" -ge 1 ] && [ "$choice" -le "$n" ]; then
      read -r url name state <<<"${hubs[$((choice - 1))]}"
      ROLE=agent; NEXMESH_HUB="$url"
    elif [ "$choice" = "$((n + 1))" ]; then
      ROLE=hub
    elif [ "$choice" = "$((n + 2))" ]; then
      ROLE=agent; NEXMESH_HUB=$(read_tty "Hub address (for example http://100.64.0.1:8089):" "")
      [ -n "$NEXMESH_HUB" ] || die "No address given."
    else
      die "Nothing chosen."
    fi
  fi
  if [ "$ROLE" = hub ]; then ok "This machine will be the hub"; else ok "This machine will join $NEXMESH_HUB"; fi
}

has_tool() { command -v "$1" >/dev/null || [ -x "$HOME/.local/bin/$1" ]; }

# A yes/no question whose answer is "no" when Enter is pressed.
ask_no() {
  local answer
  printf '  %s?%s %s [y/N] ' "$Y" "$N" "$1" >/dev/tty
  read -r answer </dev/tty || answer=n
  case "$answer" in y|Y|yes|Yes) return 0 ;; *) return 1 ;; esac
}

# Claude Code and Codex are driven through an ACP adapter of about 400 MB each; OpenCode, Gemini
# and Antigravity speak ACP themselves. Install only the ones wanted: given with --adapters, kept
# from the last install, or asked, with the tools found on this machine as the default.
choose_adapters() {
  local given="${1:-}" name chosen=() found=() add=()
  step "Choosing the ACP adapters"
  for name in claude codex; do has_tool "$name" && found+=("$name"); done
  if [ -n "$given" ]; then
    NEXMESH_ADAPTERS="$given"
  elif [ -n "${NEXMESH_ADAPTERS:-}" ]; then
    # an update keeps the earlier choice; point out a tool installed since
    for name in "${found[@]}"; do
      case ",$NEXMESH_ADAPTERS," in *",$name,"*) ;; *) add+=("$name") ;; esac
    done
    [ ${#add[@]} -gt 0 ] && warn "${add[*]} is on this machine now, without its adapter. To add it: nexmesh adapters add ${add[0]}"
  elif [ "${NEXMESH_YES:-}" = "1" ] || ! { : </dev/tty; } 2>/dev/null; then
    NEXMESH_ADAPTERS=$(IFS=,; echo "${found[*]}")
  else
    for name in claude codex; do
      local label; label=$([ "$name" = claude ] && echo "Claude Code" || echo "Codex")
      if has_tool "$name"; then
        ask "Install the $label adapter (about 400 MB)? $label is on this machine." && chosen+=("$name")
      else
        ask_no "Install the $label adapter (about 400 MB)? $label is not installed here." && chosen+=("$name")
      fi
    done
    NEXMESH_ADAPTERS=$(IFS=,; echo "${chosen[*]}")
  fi
  NEXMESH_ADAPTERS="${NEXMESH_ADAPTERS// /}"
  [ -n "$NEXMESH_ADAPTERS" ] || NEXMESH_ADAPTERS=none
  for name in ${NEXMESH_ADAPTERS//,/ }; do
    case "$name" in claude|codex|none) ;; *) die "Unknown adapter '$name': choose from claude, codex, none." ;; esac
  done
  if [ "$NEXMESH_ADAPTERS" = none ]; then
    ok "No adapters: Claude Code and Codex will not be offered. Add one later: nexmesh adapters add claude"
  else
    ok "Adapters: ${NEXMESH_ADAPTERS//,/, }. OpenCode, Gemini and Antigravity need none."
  fi
}

# ── Install ──────────────────────────────────────────────────────────────────

get_code() {
  step "Getting the code"
  if [ -d "$NEXMESH_DIR/.git" ]; then
    git -C "$NEXMESH_DIR" fetch --quiet origin "$NEXMESH_BRANCH"
    if ! git -C "$NEXMESH_DIR" merge --ff-only --quiet FETCH_HEAD 2>/dev/null; then
      die "$NEXMESH_DIR has changes of its own, so it cannot be updated. Commit or remove them first."
    fi
    ok "Updated $NEXMESH_DIR to $(git -C "$NEXMESH_DIR" log -1 --format='%h %s')"
  elif [ -e "$NEXMESH_DIR" ] && [ -n "$(ls -A "$NEXMESH_DIR" 2>/dev/null)" ]; then
    die "$NEXMESH_DIR already exists and is not NexMesh. Set NEXMESH_DIR to another folder."
  else
    git clone --quiet --branch "$NEXMESH_BRANCH" "$NEXMESH_REPO" "$NEXMESH_DIR"
    ok "Cloned into $NEXMESH_DIR"
  fi
}

install_python() {
  step "Installing Python packages"
  [ -x "$NEXMESH_DIR/.venv/bin/python" ] || python3 -m venv "$NEXMESH_DIR/.venv"
  local reqs="$NEXMESH_DIR/requirements.txt"
  [ "$ROLE" = agent ] && reqs="$NEXMESH_DIR/agent/requirements.txt"
  "$NEXMESH_DIR/.venv/bin/pip" install --quiet --disable-pip-version-check -r "$reqs" 2>&1 | indent
  ok "Packages installed in $NEXMESH_DIR/.venv"
}

write_config() {
  step "Writing the settings"
  mkdir -p "$CONFIG_DIR" "$NEXMESH_DATA_DIR"
  chmod 700 "$NEXMESH_DATA_DIR"
  local tmp; tmp=$(mktemp)
  {
    echo "# NexMesh settings, read by the service and by the 'nexmesh' command."
    echo "# Change them here, then run: nexmesh restart. Every setting: $NEXMESH_DIR/deploy/README.md"
    echo "NEXMESH_HOST=$TS_IP"
    echo "NEXMESH_PORT=$NEXMESH_PORT"
    echo "NEXMESH_DATA_DIR=$NEXMESH_DATA_DIR"
    echo "NEXMESH_DIR=$NEXMESH_DIR"
    echo "NEXMESH_SERVICE=$NEXMESH_SERVICE"
    echo "NEXMESH_REPO=$NEXMESH_REPO"
    echo "NEXMESH_BRANCH=$NEXMESH_BRANCH"
    echo "NEXMESH_BIN_DIR=$NEXMESH_BIN_DIR"
    echo "NEXMESH_ROLE=$ROLE"
    echo "NEXMESH_ADAPTERS=$NEXMESH_ADAPTERS"
    if [ "$ROLE" = agent ]; then
      # what agent/agent.py reads
      echo "NEXMESH_HUB=$NEXMESH_HUB"
      echo "HUB_URL=$NEXMESH_HUB"
      echo "AGENT_HOST=$TS_IP"
      echo "AGENT_PORT=$NEXMESH_PORT"
      echo "AGENT_PUBLIC_URL=http://$TS_IP:$NEXMESH_PORT"
      echo "AGENT_DATA_DIR=$NEXMESH_DATA_DIR"
    fi
    # keep anything the owner added (NEXMESH_ALLOWED_USERS, AGENT_NAME, ...)
    if [ -f "$ENV_FILE" ]; then
      grep -vE '^(# NexMesh settings|# Change them here|NEXMESH_(HOST|PORT|DATA_DIR|DIR|SERVICE|REPO|BRANCH|BIN_DIR|ROLE|HUB|ADAPTERS)=|(HUB_URL|AGENT_HOST|AGENT_PORT|AGENT_PUBLIC_URL|AGENT_DATA_DIR)=)' "$ENV_FILE" || true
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
  cat > "$UNIT_DIR/$NEXMESH_SERVICE.service" <<EOF
# Written by the NexMesh installer; running it again replaces this file.
[Unit]
Description=$([ "$ROLE" = agent ] && echo "NexMesh agent (this machine in the NexMesh at $NEXMESH_HUB)" || echo "NexMesh (coding agents in the browser)")
After=network-online.target redis-server.service tailscaled.service
Wants=network-online.target

[Service]
WorkingDirectory=$NEXMESH_DIR
EnvironmentFile=$ENV_FILE
Environment=PATH=$(agent_path)
ExecStart=$NEXMESH_DIR/.venv/bin/python $([ "$ROLE" = agent ] && echo agent/agent.py || echo main.py)
Restart=always
RestartSec=5
# a runaway agent must not take the machine down: past these it is slowed, then stopped
MemoryHigh=60%
MemoryMax=75%

[Install]
WantedBy=default.target
EOF
  systemctl --user daemon-reload
  # an older NexMesh holds the port; anything else there would answer in its place
  systemctl --user stop "$NEXMESH_SERVICE" 2>/dev/null || true
  if (exec 3<>"/dev/tcp/$TS_IP/$NEXMESH_PORT") 2>/dev/null; then
    if curl -s -m 3 "http://$TS_IP:$NEXMESH_PORT/api/health" 2>/dev/null | grep -q '"node_id"'; then
      die "A NexMesh agent set up by hand is already running on port $NEXMESH_PORT. Stop it and keep it from starting again (for example: sudo systemctl disable --now <its service>), then run this again."
    fi
    die "Port $NEXMESH_PORT is already used by another program on this machine. Choose another, e.g. NEXMESH_PORT=$((NEXMESH_PORT + 1)), and run the installer again."
  fi
  systemctl --user enable --quiet "$NEXMESH_SERVICE"
  systemctl --user restart "$NEXMESH_SERVICE"
  ok "Service $NEXMESH_SERVICE started"
  if [ "$(loginctl show-user "$(id -un)" -p Linger --value 2>/dev/null)" != "yes" ]; then
    if loginctl enable-linger "$(id -un)" 2>/dev/null || sudo loginctl enable-linger "$(id -un)"; then
      record_installed linger
      ok "NexMesh keeps running after you log out"
    else
      warn "Could not turn on lingering: NexMesh stops when you log out. Fix: sudo loginctl enable-linger $(id -un)"
    fi
  fi
}

install_command() {
  mkdir -p "$BIN_DIR"
  ln -sf "$NEXMESH_DIR/deploy/nexmesh" "$BIN_DIR/nexmesh"
  ok "Command installed: $BIN_DIR/nexmesh"
  case ":$PATH:" in *":$BIN_DIR:"*) ;; *) warn "$BIN_DIR is not in your PATH; add it to use 'nexmesh'." ;; esac
}

wait_until_up() {
  if [ "$ROLE" = agent ]; then wait_until_joined; return; fi
  for _ in $(seq 1 40); do
    # its own app manifest, so another program on the port does not count
    if curl -sf "http://$TS_IP:$NEXMESH_PORT/manifest.json" 2>/dev/null | grep -q '"NexMesh'; then
      ok "NexMesh is answering"; return 0
    fi
    sleep 0.5
  done
  journalctl --user -u "$NEXMESH_SERVICE" -n 20 --no-pager 2>/dev/null | indent || true
  die "NexMesh did not start. See the log above, or run: nexmesh logs"
}

# The agent registers itself with the hub when it starts; see that it is listed there.
wait_until_joined() {
  local url="http://$TS_IP:$NEXMESH_PORT" up=0
  for _ in $(seq 1 40); do
    curl -sf "$url/api/health" 2>/dev/null | grep -q '"node_id"' && { up=1; break; }
    sleep 0.5
  done
  if [ "$up" != 1 ]; then
    journalctl --user -u "$NEXMESH_SERVICE" -n 20 --no-pager 2>/dev/null | indent || true
    die "The agent did not start. See the log above, or run: nexmesh logs"
  fi
  ok "The agent is running at $url"
  for _ in $(seq 1 40); do
    if curl -sf "$NEXMESH_HUB/api/nodes" 2>/dev/null | python3 -c '
import json, sys
url = sys.argv[1]
nodes = json.load(sys.stdin).get("nodes", [])
sys.exit(0 if any(n.get("url", "").rstrip("/") == url and n.get("status") == "online" for n in nodes) else 1)' "$url"; then
      ok "Joined the NexMesh at $NEXMESH_HUB"; return 0
    fi
    sleep 1
  done
  journalctl --user -u "$NEXMESH_SERVICE" -n 20 --no-pager 2>/dev/null | indent || true
  die "The agent runs, but the hub has not listed it. The hub must be able to reach $url (both on Tailscale)."
}

summary() {
  local tool found=() missing=()
  for tool in claude codex opencode gemini agy; do
    if command -v "$tool" >/dev/null || [ -x "$HOME/.local/bin/$tool" ]; then found+=("$tool"); else missing+=("$tool"); fi
  done
  if [ "$ROLE" = agent ]; then
    title "${G}This machine is $([ "$1" = 1 ] && echo "updated in" || echo "now part of") your NexMesh.${N}"
    echo
    echo "  In NexMesh ($NEXMESH_HUB), choose ${B}$(hostname)${N} when you open a project."
    if [ ${#found[@]} -gt 0 ]; then echo "  Agents found here: ${found[*]}"
    else echo "  ${Y}No agent CLI found here.${N} Install one (claude, codex, opencode, gemini, agy), then: nexmesh restart"; fi
    echo
    echo "  Manage it with: nexmesh status | logs | update | doctor | uninstall"
    echo
    return 0
  fi
  title "${G}NexMesh is $([ "$1" = 1 ] && echo updated || echo installed).${N}"
  echo
  echo "  Open it on any of your devices signed in to Tailscale:"
  [ -n "${TS_NAME:-}" ] && echo "    ${B}http://$TS_NAME:$NEXMESH_PORT${N}"
  echo "    ${B}http://$TS_IP:$NEXMESH_PORT${N}"
  echo
  if [ ${#found[@]} -gt 0 ]; then
    echo "  Agents found: ${found[*]}"
    echo "  Claude Code, Codex and Antigravity can be signed in to from the page."
  else
    echo "  ${Y}No agent CLI found.${N} Install at least one (claude, codex, opencode, gemini, agy),"
    echo "  then run: nexmesh restart"
  fi
  echo
  echo "  Manage it with: nexmesh status | logs | restart | update | doctor | uninstall"
  echo "  Only you (your Tailscale account) can use it. To let others in, see $NEXMESH_DIR/README.md"
  echo
}

main "$@"
