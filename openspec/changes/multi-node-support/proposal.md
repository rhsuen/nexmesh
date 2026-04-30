## Why

Nexus currently only executes Claude CLI on the local machine. Users want to control and dispatch tasks to remote machines from a single interface, enabling distributed AI workstation management without switching between devices.

## What Changes

- Hub gains a node registry: register, list, and remove remote agent nodes
- `POST /api/chat` accepts a `node_id` parameter to route tasks to a specific node
- Hub proxies SSE streams from remote agents back to the frontend transparently
- A new lightweight **Nexus Agent** service runs on each remote machine
- Agent authenticates requests from the Hub via a pre-shared Bearer token
- Frontend session creation modal adds a node selection step
- Each session stores which node it runs on

## Capabilities

### New Capabilities

- `node-registry`: Register, list, and remove remote Nexus Agent nodes on the Hub
- `task-routing`: Route tasks to a specific node (local or remote) when creating a session
- `stream-proxy`: Hub proxies remote agent SSE streams back to the frontend
- `nexus-agent`: Lightweight FastAPI service that runs on remote machines, accepts tasks, executes Claude CLI locally, and streams results

### Modified Capabilities

- `session-creation`: Session creation modal now includes a node selector step before workdir selection

## Impact

- **main.py (Hub)**: New endpoints `/api/nodes`, modified `/api/chat`
- **New file `agent.py`**: Standalone Nexus Agent service
- **index.html**: Session creation modal gains node selection step; session object stores `nodeId`
- **Dependencies**: `httpx` added to Hub for async HTTP calls to remote agents
- **No breaking changes** to existing local-only sessions
