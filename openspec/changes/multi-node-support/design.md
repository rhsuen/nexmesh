## Context

Nexus is a FastAPI + Redis PWA that wraps Claude CLI. Currently all task execution is local. The Hub runs `asyncio.create_subprocess_exec` directly. Sessions and processes are tracked in-memory and Redis on this single machine.

Adding multi-node support requires the Hub to forward tasks to remote agents over HTTP, proxy their SSE streams, and track which node each session belongs to.

## Goals / Non-Goals

**Goals:**
- Hub can register remote Nexus Agent nodes with a name, URL, and auth token
- Tasks can be routed to any registered node (or local) at session creation time
- SSE streams from remote agents are proxied transparently to the frontend
- A standalone `agent.py` runs on remote machines with Bearer token auth
- Frontend shows available nodes when creating a new session

**Non-Goals:**
- Cross-node session resume (sessions remain local to the node that started them)
- Load balancing or automatic failover
- Node-to-node communication
- Real-time node health monitoring (only checked at registration and on demand)

## Decisions

### 1. HTTP proxying over SSH
**Decision**: Remote agents expose an HTTP API; Hub calls them with `httpx`.
**Why**: Simpler than SSH, no key management, works through firewalls with port forwarding. Agents are stateless HTTP services.
**Alternative considered**: SSH subprocess forwarding — rejected due to connection management complexity.

### 2. Node registry in Redis (not file)
**Decision**: Store registered nodes in Redis as a hash (`nexus:nodes`).
**Why**: Already using Redis; survives server restarts; consistent with existing persistence approach.
**Alternative considered**: JSON file — simpler but requires file locking for concurrent writes.

### 3. Hub proxies SSE stream (not redirect)
**Decision**: Hub fetches the agent's SSE stream and re-yields it to the frontend.
**Why**: Frontend only needs to know the Hub URL; no CORS issues; Hub can inject metadata.
**Alternative considered**: Redirect frontend directly to agent — exposes agent URL/token to frontend.

### 4. Agent as stripped-down copy of main.py
**Decision**: `agent.py` is a standalone FastAPI app with only task endpoints + Bearer auth middleware.
**Why**: Self-contained, easy to deploy on any machine with `pip install` + run. No frontend, no push notifications, no session import.

### 5. Session stores node_id
**Decision**: Add `nodeId` to the session localStorage object. Local execution uses `nodeId: "local"`.
**Why**: Allows UI to show which node each session runs on; needed for routing subsequent messages in the same session to the correct node.

### 6. Push notification triggered from proxied stream (not callback)
**Decision**: Hub detects task completion by watching for `{"type":"done"}` in the proxied SSE stream, then sends push notification directly.
**Why**: Hub already reads the full stream during proxying. A separate Agent→Hub callback creates bidirectional coupling, requires Agent to know Hub's URL and token, and adds an extra endpoint to secure.
**Alternative considered**: Agent calls `POST /api/internal/task-done` on Hub — rejected due to coupling and unnecessary complexity.

### 7. Generic proxy for Agent endpoints (`/api/proxy/{node_id}/{path}`)
**Decision**: Hub exposes one generic proxy endpoint that forwards any request to the target node. Frontend uses this for `/api/files` and `/api/mkdir` on remote nodes.
**Why**: Avoids maintaining a growing list of per-endpoint proxy routes on the Hub as Agent capabilities expand. One proxy route covers all current and future Agent endpoints.
**Alternative considered**: Explicit proxy route per endpoint — rejected because it scales poorly.

### 8. Agent tokens stored as plaintext in Redis
**Decision**: Store agent tokens as-is in Redis (not hashed).
**Why**: Hub needs the original token to authenticate outgoing requests to agents. Hashing would make the token unusable. Tokens are high-entropy random strings, not passwords — the security model relies on restricting Redis access, not obscuring token values.
**Mitigation**: Redis must not be publicly exposed; use a strong random token (32+ bytes).

## Risks / Trade-offs

- **Remote agent unreachable mid-task** → Hub's proxy stream gets a connection error and sends `{"type":"error","message":"node connection lost"}` to frontend. User must manually abort.
- **Token stored in Redis plaintext** → Anyone with Redis access can read agent tokens. Mitigation: Redis bound to localhost only, not exposed publicly.
- **No session sync between nodes** → `--resume` only works on the node that started the session. Documented as known limitation.
- **Agent behind NAT** → Hub must be able to reach the agent's URL directly. Agents behind NAT require port forwarding or a tunnel (e.g. ngrok). Documented in setup guide.
- **Agent has no rate limiting** → A compromised token gives full Claude CLI access on that machine. Mitigation: token rotation, keep agent port not publicly exposed.

## Migration Plan

1. Deploy `agent.py` on remote machines (no changes to existing Hub)
2. Add `httpx` to Hub dependencies
3. Deploy updated `main.py` (backwards compatible — local sessions unaffected)
4. Register remote nodes via UI or API
5. Rollback: remove `node_id` routing in `POST /api/chat`; all sessions fall back to local

## Open Questions

- Should node health be checked periodically (background task on Hub, every 60s) or only on-demand (at registration + manual refresh)?
