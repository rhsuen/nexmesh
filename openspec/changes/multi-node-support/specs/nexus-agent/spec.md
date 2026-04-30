## ADDED Requirements

### Requirement: Agent authenticates all requests
The agent SHALL reject requests without a valid Bearer token.

#### Scenario: Missing token
- **WHEN** any request arrives without Authorization header
- **THEN** response is HTTP 401

#### Scenario: Invalid token
- **WHEN** any request arrives with wrong Bearer token
- **THEN** response is HTTP 401

#### Scenario: Valid token
- **WHEN** request arrives with correct Bearer token
- **THEN** request is processed normally

### Requirement: Agent health check is public
The health endpoint SHALL not require authentication so Hub can verify connectivity before storing the token.

#### Scenario: Health check
- **WHEN** `GET /api/health` is called (no auth required)
- **THEN** response is `{status: "ok", node_id: "<uuid>", name: "<name>", version: "1.0.0"}`

### Requirement: Agent accepts and executes tasks
The agent SHALL run Claude CLI locally and return a task_id.

#### Scenario: Start task
- **WHEN** `POST /api/chat` is called with valid auth and `{message, workdir, session_id}`
- **THEN** agent starts Claude CLI subprocess, stores task in Redis, returns `{task_id}`

### Requirement: Agent streams task events
The agent SHALL stream Claude CLI output as SSE.

#### Scenario: Stream running task
- **WHEN** `GET /api/stream/{task_id}` is called
- **THEN** SSE stream of Claude events is returned until task completes

### Requirement: Agent can abort a task
The agent SHALL kill the Claude subprocess on abort request.

#### Scenario: Abort running task
- **WHEN** `POST /api/abort` is called with `{proc_id}`
- **THEN** subprocess is killed and task status set to done
