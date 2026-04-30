## ADDED Requirements

### Requirement: Proxy remote SSE stream
The Hub SHALL proxy the remote agent's SSE stream transparently to the frontend.

#### Scenario: Successful proxy
- **WHEN** `GET /api/stream/{task_id}` is called for a task running on a remote node
- **THEN** Hub opens an SSE connection to the agent's `/api/stream/{task_id}` and re-yields each event to the frontend

#### Scenario: Remote task not found
- **WHEN** `GET /api/stream/{task_id}` is called but the agent returns 404
- **THEN** Hub returns HTTP 404 to the frontend

#### Scenario: Remote agent disconnects mid-stream
- **WHEN** the agent connection drops while streaming
- **THEN** Hub sends `data: {"type":"error","message":"node connection lost"}\n\n` and closes the stream

### Requirement: Hub knows which node owns each task
The Hub SHALL store task-to-node mapping so it can route stream requests.

#### Scenario: Stream request for remote task
- **WHEN** `GET /api/stream/{task_id}` is called
- **THEN** Hub looks up the node for this task_id in Redis and proxies accordingly

#### Scenario: Stream request for local task
- **WHEN** `GET /api/stream/{task_id}` is called for a local task
- **THEN** Hub handles it locally (existing behavior)
