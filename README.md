# Nexus

[繁體中文](README.zh-TW.md)

Use the coding agents on your own machines from any browser, your phone included.

Nexus is a small web app you run on a Linux machine. It talks to the agent CLIs you already
use there (Claude Code, Codex, OpenCode, Gemini CLI and Antigravity) through the
[Agent Client Protocol](https://agentclientprotocol.com), and gives you one place to chat with
them, watch what they do, answer their questions, and look at the files they change. Other
machines can join, so one page reaches all of them.

It is a personal tool: it runs as you, with your shell and your agents' sign-ins. Who can open
it is decided by [Tailscale](https://tailscale.com), not by a password.

## What you get

- **Chat with each agent.** Answers stream in as they are written, with tool calls, diffs,
  permission prompts and the agent's questions in line. Pick the model, mode and effort; use
  the agent's slash commands, `@` to mention files, and paste or attach pictures.
- **Your existing chats.** Chats started in the terminal show up in the sidebar, grouped by
  project, and carry on where they stopped.
- **Sign in from the page.** Claude Code, Codex and Antigravity can be signed in to without a
  terminal.
- **A terminal** in the browser, opening in the chat's project folder.
- **Files.** Browse, preview (code, pictures, PDF, and Office files with LibreOffice), upload,
  download, rename, move, delete, and copy files between machines.
- **Git changes.** See what the agent changed, read the diff, commit the files you choose,
  undo changes, and switch branches.
- **More machines.** Run the agent on another computer and pick it from the same page.
- **On your phone.** A layout for small screens; install it as an app, and get a notification
  when a task finishes.

## How it works

```
 browser ──Tailscale──▶ hub (main.py) ──ACP──▶ claude / codex / opencode / gemini / agy
                          │
                          └──Tailscale──▶ agent on another machine ──ACP──▶ its agents
```

- **Hub** (`main.py`, `backend/`): the web app. A Python (FastAPI) process with Redis for the
  live chat events and SQLite for its own records.
- **Agent** (`nexus-agent/`): the same code on another machine, without the web page. It
  registers with the hub, which forwards requests to it.
- **ACP adapters**: small Node.js programs that let Nexus drive each CLI. The install script
  puts them and a private Node.js 22 in Nexus's data folder.

## Requirements

- Linux with systemd, Python 3.10 or newer, Redis, `git`, and `npm` (for the adapters)
- Tailscale, signed in, on the hub and on every device you open Nexus from
- At least one agent CLI installed: `claude`, `codex`, `opencode`, `gemini` or `agy`

## Install

A one-line installer is on the way. Until then:

```bash
git clone https://github.com/rhsuen/nexus.git ~/nexus && cd ~/nexus
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
deploy/install-acp.sh
NEXUS_HOST=$(tailscale ip -4) .venv/bin/python main.py
```

Then open `http://<the machine's Tailscale name or IP>:8089` on any of your devices.
To keep it running, install it as a systemd service: see [deploy/README.md](deploy/README.md),
which also lists every setting.

To add another machine, see [nexus-agent/README.md](nexus-agent/README.md).

## Who can use it

Nexus has no passwords. Every request is checked with Tailscale (`tailscale whois`):

- By default only the Tailscale user who owns the hub machine gets in. Add others with
  `NEXUS_ALLOWED_USERS`. Anyone you add gets everything you have, the shell included.
- Requests from outside your tailnet, from Funnel, or from tagged devices are refused.
- Other web pages open in your browser cannot use it: the address must be the machine's own,
  and anything that changes something must come from Nexus's page.

Remote agents accept only the hub, by a token they make on first start.

## Development

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest
```

The tests run every machine API against both the hub and the agent, in a throwaway home
folder (they use Redis database 15, which they empty when done).

## License

[MIT](LICENSE). Third-party files in `static/vendor/` keep their own licenses
([list](static/vendor/README.md)).

Nexus is not affiliated with Anthropic, OpenAI, Google, or the makers of OpenCode.
