# Deploying the NexMesh hub

The hub is one Python process (`main.py`) plus Redis. Remote machines run the agent from
[`agent/`](../agent) instead.

## Requirements

- Linux with Python 3.10+, `redis-server`, and Node.js/npm (for the ACP adapters)
- Tailscale, signed in, on the hub and on every device you use NexMesh from
- The tools you want to drive, already signed in: `claude`, `codex`, and optionally
  `opencode`, `gemini` or `agy` (Antigravity)

## Install

The easy way is the installer in the repository root, which does all of the below:

```bash
curl -fsSL https://raw.githubusercontent.com/rhsuen/nexmesh/main/install.sh | bash
```

It keeps its settings in `~/.config/nexmesh/nexmesh.env` and its data in `~/.local/share/nexmesh`.
By hand:

```bash
git clone https://github.com/rhsuen/nexmesh.git ~/nexmesh && cd ~/nexmesh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
deploy/install-acp.sh            # installs the ACP adapters and a private Node.js 22 in ~/.local/share/nexmesh/acp
```

NexMesh talks to each tool through its ACP adapter. The adapters need Node.js 22; the script
installs a private copy, so the system Node can be older. Claude and Codex reuse your existing
`claude` / `codex` login.

## Run it as a service (systemd user unit)

`~/.config/systemd/user/nexmesh.service` (the template is `deploy/nexmesh.service`):

```ini
[Service]
WorkingDirectory=%h/nexmesh
ExecStart=%h/nexmesh/.venv/bin/python main.py
Restart=always
RestartSec=5
# A runaway turn must not take the machine down: past these the service is slowed, then killed.
MemoryHigh=5G
MemoryMax=6G
Environment=PATH=%h/.local/bin:%h/.opencode/bin:/usr/local/bin:/usr/bin:/bin
Environment=NEXMESH_HOST=<tailscale-ip>
Environment=NEXMESH_PORT=8089
```

```bash
loginctl enable-linger $USER          # keep it running after you log out
systemctl --user daemon-reload
systemctl --user enable --now nexmesh
systemctl --user restart nexmesh        # after Python changes; static files are served live
```

Size `MemoryMax` to the machine. Each running turn starts an agent process, and
`NEXMESH_ACP_MAX_TURNS` limits how many run at once.

## Settings

| Variable | Meaning |
| --- | --- |
| `NEXMESH_HOST`, `NEXMESH_PORT` | Address to listen on |
| `NEXMESH_REDIS_URL` | Redis connection (task events, nodes, push subscriptions) |
| `NEXMESH_DATA_DIR` | Where the hub keeps its own data |
| `NEXMESH_WORKDIR` | Default working folder for new chats |
| `NEXMESH_ACP_NODE`, `NEXMESH_ACP_ADAPTER`, `NEXMESH_ACP_CODEX_ADAPTER` | Paths to Node.js and the two adapters, if not in the default place |
| `NEXMESH_ACP_MAX_TURNS` | Turns that may run at once |
| `NEXMESH_ACP_SUGGESTIONS=1` | Turn on prompt suggestions (off by default) |
| `NEXMESH_ALLOWED_USERS` | More Tailscale logins that may use the hub, comma separated (the machine's owner always may) |
| `NEXMESH_ALLOWED_TAGS` | Tailscale tags whose devices may use it, e.g. `tag:nexmesh` (none by default) |
| `NEXMESH_ALLOWED_HOSTS` | More host names for the address bar, e.g. a custom DNS name for the Tailscale IP |
| `NEXMESH_TAILSCALE_SOCKET` | Path to tailscaled's socket, if not `/run/tailscale/tailscaled.sock` |

## Who can use it: Tailscale

NexMesh has no passwords. [Tailscale](https://tailscale.com) decides who gets in, so the hub machine
must run Tailscale, and so must every device you open NexMesh on.

- A request from a tailnet device is looked up with `tailscale whois`. It is let in when the
  device belongs to an allowed Tailscale user. By default that is the user who owns the hub
  machine; add others with `NEXMESH_ALLOWED_USERS`. Tagged devices (servers, Funnel) are refused
  unless their tag is in `NEXMESH_ALLOWED_TAGS`.
- Requests from the hub machine itself (`127.0.0.1`) are let in. A request forwarded by a local
  proxy is checked by its Tailscale user instead: `tailscale serve` works, Funnel and other
  proxies are refused.
- Requests from other web pages in the same browser are refused: the address in the browser
  must be the machine's (an IP, its Tailscale name or `*.ts.net`), and anything that changes
  something, including the terminal, must come from NexMesh's own page.

Set `NEXMESH_HOST` to the machine's Tailscale IP. Do not open the port to the internet: everything
from outside the tailnet is refused anyway, but there is no reason to show it.

Sharing with someone else: share the hub machine with them in the Tailscale admin console, then
add their login to `NEXMESH_ALLOWED_USERS`. They get the same access you have, including the shell.

## Remote machines

Run [`agent/`](../agent) on each one, from a checkout of this repository: the agent
uses the hub's `backend/` package, so both machines run the same code (`agent/install-acp.sh`
installs its adapters and Node.js 22). Redeploy it after hub updates that add file or session features:
an old agent answers "update its agent".
