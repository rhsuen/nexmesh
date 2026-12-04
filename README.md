# NexMesh

**Code from anywhere. Every machine a node. Every agent in one place.**

[繁體中文](README.zh-TW.md)

Use the coding agents on your own machines from any browser, your phone included.

NexMesh is a small web app you run on a Linux machine. It talks to the agent CLIs you already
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
- **More machines.** Add another computer with one line (the page gives it to you), then pick
  it from the same page.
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
- **Agent** (`agent/`): the same code on another machine, without the web page. It
  registers with the hub, which forwards requests to it.
- **ACP adapters**: small Node.js programs that let NexMesh drive each CLI. The install script
  puts them and a private Node.js 22 in NexMesh's data folder.

## Requirements

- Linux with systemd (Ubuntu, Debian and others), x86-64 or ARM64
- Tailscale on the hub and on every device you open NexMesh from
- At least one agent CLI: `claude`, `codex`, `opencode`, `gemini` or `agy`
- About 1.5 GB of disk: the Claude and Codex adapters each bring their own copy of their CLI

Node.js 22 is set up for you. On Debian and Ubuntu, the installer also offers to install
Python 3.10+, git and Redis if they are missing; elsewhere it tells you what to install.

## Install

Run this as yourself (not root) on the machine your agents are on:

```bash
curl -fsSL https://raw.githubusercontent.com/rhsuen/nexmesh/main/install.sh | bash
```

It checks the machine, asks before installing anything with `sudo` (Redis, Python's venv, or
Tailscale, if missing), puts the code in `~/nexmesh`, and runs NexMesh as a systemd user service on
this machine's Tailscale address. At the end it prints the address to open.

Then use the `nexmesh` command:

| | |
|---|---|
| `nexmesh status` | is it running, and its address |
| `nexmesh logs -f` | follow the log |
| `nexmesh update` | get the latest version and restart (running the installer again does the same) |
| `nexmesh doctor` | check everything it needs |
| `nexmesh config` | edit the settings, then `nexmesh restart` |
| `nexmesh uninstall` | remove it (asks before deleting any data) |

To install by hand instead, or for every setting, see [deploy/README.md](deploy/README.md).

### Add another machine

In NexMesh, open the machine chooser (or the project picker) and click **Add a machine**. It
shows one line to run on the other computer, as the user NexMesh should work as there:

```bash
curl -fsSL http://<hub>:8089/install.sh | bash -s -- --agent --hub http://<hub>:8089
```

The hub hands out its own installer and code, so that computer needs only Linux with systemd
and Tailscale, signed in with the same account (or one in `NEXMESH_ALLOWED_USERS`). It installs
the agent, joins the hub, and the page tells you when it is there. On that computer, `nexmesh
update` takes the hub's current version and `nexmesh uninstall` also takes it off the hub's list.
More: [agent/README.md](agent/README.md).

## Who can use it

NexMesh has no passwords. Every request is checked with Tailscale (`tailscale whois`):

- By default only the Tailscale user who owns the hub machine gets in. Add others with
  `NEXMESH_ALLOWED_USERS`. Anyone you add gets everything you have, the shell included.
- Requests from outside your tailnet, from Funnel, or from tagged devices are refused.
- Other web pages open in your browser cannot use it: the address must be the machine's own,
  and anything that changes something must come from NexMesh's page.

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

NexMesh is not affiliated with Anthropic, OpenAI, Google, or the makers of OpenCode.
