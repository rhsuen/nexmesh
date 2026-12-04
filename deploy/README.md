# Deploying the Nexus hub

The hub is one Python process (`main.py`) plus Redis. Remote machines run the agent from
[`nexus-agent/`](../nexus-agent) instead.

`legacy-agent/` holds older standalone agent packaging, kept for reference.

## Requirements

- Linux with Python 3.10+, `redis-server`, and Node.js/npm (for the ACP adapters)
- The tools you want to drive, already signed in: `claude`, `codex`, and optionally
  `opencode`, `gemini` or `agy` (Antigravity)

## Install

```bash
git clone <repo> ~/my_projects/nexus && cd ~/my_projects/nexus
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
deploy/install-acp.sh            # installs the ACP adapters and a private Node.js 22 in ~/claude-web/acp
```

Nexus talks to each tool through its ACP adapter. The adapters need Node.js 22; the script
installs a private copy, so the system Node can be older. Claude and Codex reuse your existing
`claude` / `codex` login.

## Run it as a service (systemd user unit)

`~/.config/systemd/user/nexus.service` (see `claude-web.service` in the repo root for a template):

```ini
[Service]
WorkingDirectory=%h/my_projects/nexus
ExecStart=%h/my_projects/nexus/.venv/bin/python main.py
Restart=always
RestartSec=5
# A runaway turn must not take the machine down: past these the service is slowed, then killed.
MemoryHigh=5G
MemoryMax=6G
Environment=PATH=%h/.local/bin:%h/.opencode/bin:/usr/local/bin:/usr/bin:/bin
Environment=NEXUS_HOST=<tailscale-ip>
Environment=NEXUS_PORT=8089
```

```bash
loginctl enable-linger $USER          # keep it running after you log out
systemctl --user daemon-reload
systemctl --user enable --now nexus
systemctl --user restart nexus        # after Python changes; static files are served live
```

Size `MemoryMax` to the machine. Each running turn starts an agent process, and
`NEXUS_ACP_MAX_TURNS` limits how many run at once.

## Settings

| Variable | Meaning |
| --- | --- |
| `NEXUS_HOST`, `NEXUS_PORT` | Address to listen on |
| `NEXUS_REDIS_URL` | Redis connection (task events, nodes, push subscriptions) |
| `NEXUS_DATA_DIR` | Where the hub keeps its own data |
| `NEXUS_WORKDIR` | Default working folder for new chats |
| `NEXUS_ACP_NODE`, `NEXUS_ACP_ADAPTER`, `NEXUS_ACP_CODEX_ADAPTER` | Paths to Node.js and the two adapters, if not in the default place |
| `NEXUS_ACP_MAX_TURNS` | Turns that may run at once |
| `NEXUS_ACP_SUGGESTIONS=1` | Turn on prompt suggestions (off by default) |

## Security

There is no login. Listen only on a private address (for example your Tailscale IP) and do
not expose the port to the internet.

## Remote machines

Deploy [`nexus-agent/`](../nexus-agent) to each one (`nexus-agent/install-acp.sh` installs its
adapters and Node.js 22). Redeploy it after hub updates that add file or session features:
an old agent answers "update its agent".
