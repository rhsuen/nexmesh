#!/usr/bin/env bash
# Install the ACP adapters and Node.js 22 for the agent, in ~/.config/nexmesh-agent/acp.
# The same script as the hub's; see deploy/install-acp.sh.
AGENT=1 exec "$(dirname "$0")/../deploy/install-acp.sh" "$@"
