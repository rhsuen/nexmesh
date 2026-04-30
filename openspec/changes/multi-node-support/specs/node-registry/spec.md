## ADDED Requirements

### Requirement: List registered nodes
The Hub SHALL return all registered nodes including the local node.

#### Scenario: List nodes with no remote nodes
- **WHEN** `GET /api/nodes` is called and no remote nodes are registered
- **THEN** response includes one node with `is_local: true` and `status: online`

#### Scenario: List nodes with remote nodes
- **WHEN** `GET /api/nodes` is called and remote nodes exist
- **THEN** response includes all nodes with their `node_id`, `name`, `url`, `status`, `is_local`

### Requirement: Register a remote node
The Hub SHALL validate connectivity and store a remote node's credentials.

#### Scenario: Successful registration
- **WHEN** `POST /api/nodes` is called with valid `name`, `url`, and `token`
- **THEN** Hub calls `GET <url>/api/health` with the token, stores the node in Redis, and returns the created `NodeInfo`

#### Scenario: Unreachable node rejected
- **WHEN** `POST /api/nodes` is called but the agent URL is unreachable or returns non-200
- **THEN** response is HTTP 400 with error message

#### Scenario: Invalid token rejected
- **WHEN** `POST /api/nodes` is called but the agent returns 401 for the health check
- **THEN** response is HTTP 400 with "invalid token" error

### Requirement: Remove a registered node
The Hub SHALL remove a remote node from the registry.

#### Scenario: Remove existing node
- **WHEN** `DELETE /api/nodes/{node_id}` is called with a valid node_id
- **THEN** node is removed from Redis and response is `{ok: true}`

#### Scenario: Remove non-existent node
- **WHEN** `DELETE /api/nodes/{node_id}` is called with unknown node_id
- **THEN** response is HTTP 404
