This package holds backend support modules that used to live beside `main.py`.

- `storage.py`: SQLite-backed persistence for nodes, imported sessions, and push subscriptions
- `nodes.py`: node registry endpoints and health-check helpers
- `sessions.py`: local Claude/Codex session discovery and history parsing
- `tasks.py`: task execution, remote chat helpers, and stream normalization
