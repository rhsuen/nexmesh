## ADDED Requirements

### Requirement: Route task to local node
The Hub SHALL execute the task locally when node_id is "local" or omitted.

#### Scenario: No node_id provided
- **WHEN** `POST /api/chat` is called without `node_id`
- **THEN** task runs on the local machine (existing behavior)

#### Scenario: node_id is "local"
- **WHEN** `POST /api/chat` is called with `node_id: "local"`
- **THEN** task runs on the local machine

### Requirement: Route task to remote node
The Hub SHALL forward the task to the specified remote agent.

#### Scenario: Valid remote node
- **WHEN** `POST /api/chat` is called with a valid registered `node_id`
- **THEN** Hub forwards the request to the agent's `/api/chat` with Bearer token, returns `{task_id, node_id}`

#### Scenario: Unknown node_id
- **WHEN** `POST /api/chat` is called with an unregistered `node_id`
- **THEN** response is HTTP 404

### Requirement: Task response includes node_id
The Hub SHALL return which node is running the task.

#### Scenario: Task response
- **WHEN** any `POST /api/chat` succeeds
- **THEN** response includes `task_id` and `node_id` indicating where it runs
