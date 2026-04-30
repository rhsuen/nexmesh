## MODIFIED Requirements

### Requirement: Session creation includes node selection
The session creation flow SHALL present a node selection step before workdir selection.

#### Scenario: Only local node available
- **WHEN** user opens new session modal and no remote nodes are registered
- **THEN** node selection is skipped and flow goes directly to workdir selection

#### Scenario: Multiple nodes available
- **WHEN** user opens new session modal and remote nodes are registered
- **THEN** modal shows a node list with name and status; user must select one before proceeding to workdir

#### Scenario: Offline node shown
- **WHEN** a registered node has status offline
- **THEN** it appears in the list but is disabled and cannot be selected

#### Scenario: Session stores selected node
- **WHEN** user completes session creation
- **THEN** session object includes `nodeId` matching the selected node; all subsequent messages in this session are routed to that node
