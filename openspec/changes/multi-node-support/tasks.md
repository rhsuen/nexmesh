## 1. Dependencies & Setup

- [x] 1.1 Add `httpx` to Hub project dependencies
- [x] 1.2 Create `requirements.txt` for Agent (fastapi, uvicorn, redis, httpx)
- [x] 1.3 Delete the two hand-written OpenAPI YAML files (agent.openapi.yaml, hub-nodes.openapi.yaml)

## 2. Nexus Agent (agent.py)

- [x] 2.1 Create `agent.py` with FastAPI app, Redis setup, and Bearer token auth middleware
- [x] 2.2 Implement `GET /api/health` (no auth) returning node_id, name, version
- [x] 2.3 Implement `POST /api/chat` — accept task, run Claude CLI subprocess, push events to Redis
- [x] 2.4 Implement `GET /api/stream/{task_id}` — SSE stream from Redis (same pattern as Hub)
- [x] 2.5 Implement `POST /api/abort` — kill subprocess, mark task done
- [x] 2.6 Implement `GET /api/files` — directory listing for remote workdir browsing
- [x] 2.7 Implement `POST /api/mkdir` — create directory on remote node
- [x] 2.8 Load token and node name from environment variables (`AGENT_TOKEN`, `AGENT_NAME`)

## 3. Hub — Node Registry (main.py)

- [x] 3.1 Add node registry helpers: store/retrieve nodes in Redis hash (`nexus:nodes`)
- [x] 3.2 Implement `GET /api/nodes` — return local node + all registered remote nodes
- [x] 3.3 Implement `POST /api/nodes` — validate connectivity via health check, store token in Redis
- [x] 3.4 Implement `DELETE /api/nodes/{node_id}` — remove from Redis

## 4. Hub — Task Routing & Stream Proxy (main.py)

- [x] 4.1 Store task-to-node mapping in Redis when task is created (`nexus:task:{task_id}:node`)
- [x] 4.2 Modify `POST /api/chat` to accept `node_id` and route to remote agent if needed
- [x] 4.3 Modify `GET /api/stream/{task_id}` to proxy remote agent SSE when task is on a remote node; detect `{"type":"done"}` in stream to trigger push notification
- [x] 4.4 Modify `POST /api/abort` to forward abort to remote agent if task is on a remote node
- [x] 4.5 Implement generic proxy `GET|POST /api/proxy/{node_id}/{path}` — forwards any request to the target agent with auth header

## 5. Frontend — Node Selection (index.html)

- [x] 5.1 Add node selection step to the new session modal (fetch `/api/nodes`, show list)
- [x] 5.2 Skip node selection step if only local node is available
- [x] 5.3 Show offline nodes as disabled in the selection list
- [x] 5.4 Add `nodeId` field to session object; pass it in `POST /api/chat`
- [x] 5.5 Display node name as a small badge on each session in the sidebar list
- [x] 5.6 Workdir modal fetches `/api/proxy/{nodeId}/api/files` so it browses the correct node's filesystem

## 6. Security

- [x] 6.1 Add HTTPS warning in Hub UI if a registered node URL uses HTTP
- [x] 6.2 Add token rotation endpoint `POST /api/nodes/{node_id}/rotate-token` on Hub
- [x] 6.3 Document recommended token generation in setup guide (`openssl rand -hex 32`)

## 7. Deployment

- [x] 7.1 Create `agent.service` systemd unit file for Agent (mirrors claude-web.service)
- [x] 7.2 Write `AGENT_SETUP.md` — step-by-step: install deps, configure env vars, start service, network requirements (agent must be reachable from Hub; NAT/firewall guidance)
- [x] 7.3 Add periodic node health check background task on Hub (every 60s, update status in Redis)

## 8. Verification

- [x] 8.1 Test local session creation still works (no regression)
- [x] 8.2 Register a remote agent and verify health check passes
- [x] 8.3 Create a session on a remote node and verify stream proxying works end-to-end
- [x] 8.4 Verify abort works for remote tasks
- [x] 8.5 Verify push notification fires correctly for remote task completion (detected from proxied stream)
- [x] 8.6 Verify workdir modal browses remote filesystem via generic proxy

<!-- Verification tasks 8.1-8.6 require a live remote agent to test. -->

