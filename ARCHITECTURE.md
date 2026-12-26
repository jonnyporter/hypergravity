# Hypergravity Architecture & Protocol Contract

Hypergravity is a local-first agentic coding and chat platform (inspired by Antigravity, Codex, and Claude Code) powered by any local AI model running on your Mac via LM Studio, with a native iOS SwiftUI app for steering, approving, switching models, and coding from your iPhone over LAN or Tailscale.

## Directory Structure
- `server/`: Python 3.12 (`uv`) FastAPI + WebSocket Mac daemon (default port `8765`: plain HTTP on `127.0.0.1`, and for phones the encrypted channel of [CHANNEL.md](CHANNEL.md) on the network), launched via `python -m hypergravity_server.cli`.
- `ios/`: Native SwiftUI iOS 17+ app (`Hypergravity.xcodeproj` via XcodeGen `project.yml`).
- `start-hypergravity.sh`: One-command launcher that syncs deps and hands off to `hypergravity_server.cli` so LM Studio auto-start, pairing QR, mDNS, and Uvicorn all share a single effective config.

## Pairing & Authentication
- Settings at `~/.hypergravity/config.json` (permissions `0600`, saved atomically via temp file + `os.replace`; a broken file fails loudly instead of making new keys):
  ```json
  {
    "token": "<32-byte urlsafe secret, for programs on this Mac>",
    "mac_key": "<private key of this Mac for the channel>",
    "devices": {"<id>": {"key": "<public key of a phone>", "secret": "...", "name": "iPhone", "last_seen": "..."}},
    "server_id": "<stable UUID4>",
    "host": "0.0.0.0",
    "port": 8765,
    "lm_studio_url": "http://127.0.0.1:1234",
    "default_model": "muse-glimmer-1.5-30b-mlx",
    "default_workspace": "/Users/<user>/Developer"
  }
  ```
- `host` is where phones are let in. The web server itself always listens on `127.0.0.1` alone. With `host` set to `127.0.0.1` nothing is open to the network.
- SQLite DB at `~/.hypergravity/hypergravity.db` (overrideable via `HYPERGRAVITY_DB`, WAL mode + `busy_timeout=5000` + unique `(session_id, seq)` ordering).
- **Phones** reach everything below through the encrypted channel of [CHANNEL.md](CHANNEL.md), each with keys of its own, at home, through Tailscale and through the relay ([WORMHOLE.md](WORMHOLE.md)). Plain HTTP from the network is refused with `426`.
- **Programs on this Mac** (the Mac app, `hyg`) use plain HTTP on `127.0.0.1` with `Authorization: Bearer <token>`, also for the WebSocket `/ws/sessions/{session_id}`. The token is never taken from an address, and never from the network. A program that the helper itself has started, such as an agent and its commands, gets `403` with it ([CHANNEL.md](CHANNEL.md)).
- CORS has no wildcard origins by default; explicit browser origins can be configured via `HYPERGRAVITY_CORS_ORIGINS`.
- `/health` is unauthenticated and includes the persistent server identity:
  ```json
  {"status": "ok", "app": "Hypergravity", "server_id": "<uuid4>", "hostname": "...", "version": "..."}
  ```
- A pairing code is made for one phone, by the Mac app or `hyg`, and is good for ten minutes. What is in it stands in [CHANNEL.md](CHANNEL.md).
- Bonjour mDNS service: `_hypergravity._tcp`.

## REST API (`/api/...`)
All timestamps are ISO-8601 UTC (`YYYY-MM-DDTHH:MM:SSZ`). All JSON keys use `snake_case`.

### 1. Server Status, Telemetry & Models
- `GET /api/status`
  ```json
  {
    "hostname": "sams-macbook-pro",
    "server_id": "<uuid4>",
    "lan_url": "http://192.168.1.24:8765",
    "tailscale_url": null,
    "lm_studio_online": true,
    "loaded_models": ["muse-glimmer-1.5-30b-mlx"],
    "default_workspace": "/Users/alex/Developer",
    "memory_total_gb": 36.0,
    "memory_used_gb": 22.4,
    "memory_available_gb": 13.6,
    "swap_used_gb": 4.2
  }
  ```
- `GET /api/pairing` -> the addresses of this Mac, without any secret. `POST` makes a code for one phone:
  ```json
  {"pairing_uri": "hypergravity://pair?...", "seconds": 600}
  ```
- `GET /api/devices` -> the phones that may come in, with `connected`, `route` and `last_seen`. `DELETE /api/devices/{id}` takes one back and ends its connections.
- `GET /api/models`
  Returns ALL local LLM models discovered in LM Studio (sorted: loaded first, then Muse Glimmer 1.5 builds, then alphabetically):
  ```json
  {
    "models": [
      {
        "id": "muse-glimmer-1.5-30b-mlx",
        "display_name": "Muse Glimmer 1.5 30B",
        "architecture": "muse_glimmer",
        "params_label": "30B",
        "quant_format": "MLX",
        "size_bytes": 17404952403,
        "loaded": false,
        "is_abliterated": false,
        "is_vision": true,
        "fits_in_memory": true
      }
    ]
  }
  ```
- `POST /api/models/load`
  Body: `{"model_id": "...", "context_length": 32768}`
  Coordinated globally against active inference leases; reloads whenever the loaded instance's effective context length differs from `context_length`.
  Response: `{"status": "loaded", "model_id": "...", "context_length": 32768}`
- `POST /api/models/unload`
  Response: `{"status": "unloaded"}`

### 2. Workspaces & Live Changes Inspector
- `GET /api/workspaces?path=<optional_dir>`
  ```json
  {
    "current_path": "/Users/alex/Developer",
    "parent_path": "/Users/alex",
    "quick_paths": [{"name": "Scratch", "path": "..."}],
    "entries": [{"name": "hypergravity", "path": "...", "is_dir": true}]
  }
  ```
- `GET /api/sessions/{session_id}/changes`
  Returns subtree-scoped git status + unified diffs for modified/untracked files inside `session.workspace_path` (using NUL-delimited porcelain output and `--relative` diffs; surfaces nonzero git status errors):
  ```json
  {
    "is_git_repo": true,
    "branch": "main",
    "files": [
      {"path": "server/main.py", "status": "M", "diff": "--- a/server/main.py\n+++ b/server/main.py\n..."}
    ]
  }
  ```
- `GET /api/sessions/{session_id}/file?path=<rel_path>`
  Reads a workspace-sandboxed regular text file (bounded at 256 KiB; returns 413 if too large, 415 if binary):
  ```json
  {"path": "README.md", "content": "...", "line_count": 42}
  ```

### 3. Sessions
- `GET /api/sessions` -> `{"sessions": [SessionSummary, ...]}`
- `POST /api/sessions`
  Body:
  ```json
  {
    "title": "Optional title",
    "workspace_path": "/path/to/project",
    "model_id": "muse-glimmer-1.5-30b-mlx",
    "reasoning_effort": "medium",
    "agent_mode": "agent",
    "context_length": 32768,
    "auto_approve": false
  }
  ```
- `GET /api/sessions/{session_id}`
  ```json
  {
    "session": { ...SessionSummary },
    "messages": [ChatMessage, ...],
    "pending_approvals": [ApprovalRequest, ...],
    "pending_questions": [UserQuestion, ...],
    "queued_steers": [QueuedSteer, ...],
    "is_active": false,
    "active_state": "idle"
  }
  ```
- `PATCH /api/sessions/{session_id}`
  Body (all optional): `{"title", "model_id", "reasoning_effort", "agent_mode", "context_length", "auto_approve", "workspace_path"}`
  Switching to `ask`/`plan` or changing `workspace_path` increments the policy revision and invalidates/cancels pending approvals; workspace changes reset implicit `auto_approve` unless explicitly specified.
- `DELETE /api/sessions/{session_id}` -> `{"deleted": true}`

### 4. Approvals & Interactive Questions (REST fallbacks alongside WebSocket)
- `POST /api/approvals/{approval_id}` -> Body: `{"decision": "approve" | "reject" | "approve_session"}` -> `{"approval_id": "...", "decision": "..."}` (returns HTTP 409 for stale, already-resolved, cancelled, or cross-session approvals; `approve_session` enables `auto_approve` only if the atomic claim won and resolved a live waiter).
- `POST /api/questions/{question_id}` -> Body: `{"answer": "..."}` -> `{"question_id": "...", "answer": "..."}` (returns HTTP 400 for empty or disallowed answers when `allow_custom=false`, HTTP 409 for stale/already-answered questions).

## Core Data Models

### `PlanStep`
```json
{"title": "Inspect API contract", "status": "pending" | "in_progress" | "done" | "failed" | "skipped"}
```

### `QueuedSteer`
```json
{"id": "uuid", "content": "Also add unit tests for git diff", "mode": "queue" | "interrupt", "created_at": "..."}
```

### `UserQuestion`
```json
{
  "id": "uuid",
  "session_id": "uuid",
  "tool_call_id": "call_1",
  "question": "Which auth method should we use?",
  "options": ["Bearer token (Recommended)", "mTLS"],
  "allow_custom": true,
  "created_at": "..."
}
```

### `SessionSummary`
```json
{
  "id": "uuid",
  "title": "New Chat",
  "workspace_path": "/Users/alex/Developer/hypergravity",
  "model_id": "muse-glimmer-1.5-30b-mlx",
  "reasoning_effort": "medium",
  "agent_mode": "agent",
  "context_length": 32768,
  "auto_approve": false,
  "plan_steps": [],
  "current_focus": null,
  "created_at": "...",
  "updated_at": "...",
  "message_count": 4,
  "has_pending_approval": false,
  "has_pending_question": false
}
```
`agent_mode` values: `"ask"` (read-only Q&A), `"plan"` (read-only planning + checklist), `"agent"` (auto-read + approve writes/shell; `auto_approve` applies only to file edits, while shell commands require per-command approval), `"auto"` (autonomous inside workspace sandbox).

### `ChatMessage`
```json
{
  "id": "uuid",
  "session_id": "uuid",
  "role": "user" | "assistant" | "tool" | "steer",
  "content": "string",
  "reasoning_content": "string or null",
  "image_data_urls": ["data:image/jpeg;base64,..."],
  "tool_calls": [ToolCallItem],
  "created_at": "..."
}
```

### `ToolCallItem`
```json
{
  "id": "call_1",
  "name": "edit_file",
  "arguments_json": "{...}",
  "status": "pending_approval" | "waiting_answer" | "running" | "completed" | "rejected" | "error",
  "diff_preview": "unified diff or null",
  "output": "string or null",
  "approval_id": "uuid or null",
  "question_id": "uuid or null"
}
```

### `ApprovalRequest`
```json
{
  "id": "uuid",
  "session_id": "uuid",
  "tool_call_id": "call_1",
  "tool_name": "run_command" | "edit_file" | "write_file",
  "summary": "Run shell command: pytest -q",
  "arguments_json": "{...}",
  "diff_preview": "unified diff or null",
  "command": "command or null",
  "sandboxed": true,
  "created_at": "..."
}
```

## Agent Tools (Executed on Mac inside `workspace_path`)
Read-only & coordination tools (auto-run in all modes):
1. `list_dir(path: str = ".")`
2. `find_files(pattern: str = "*", path: str = ".")`
3. `read_file(path: str, start_line: int = 1, end_line: int = 250)`
4. `search_files(query: str, glob: str = "*")`
5. `git_status()`
6. `git_diff(path: str = "")`
7. `update_plan(steps: list[{title, status}])` - Updates live Antigravity-style checklist on iPhone.
8. `update_focus(focus: str)` - Updates live activity pill on iPhone.
9. `ask_user(question: str, options: list[str], allow_custom: bool = True)` - Pauses and renders interactive choice card on iPhone (requires at least one non-empty option when `allow_custom=false`).

Mutating / execution tools (blocked in `ask`/`plan` modes with a clear message; file edits require iPhone approval in `agent` mode unless `auto_approve=true`; `run_command` requires per-command approval in `agent` mode; auto-run in `auto` mode):
10. `edit_file(path: str, old_text: str, new_text: str)` - Unified diff preview bound to exact file preimage SHA-256 and atomic same-dir temp-file replace.
11. `write_file(path: str, content: str)` - Unified diff preview bound to exact preimage and atomic same-dir temp-file replace.
12. `run_command(command: str, timeout_seconds: int = 90)` - Strips sensitive host env vars, detaches stdin, runs inside a macOS workspace-write `sandbox-exec` profile when available (unless `HYPERGRAVITY_DISABLE_SANDBOX=1`), streams bounded output (64 KiB cap) via `tool_output_delta`, and terminates the entire process group on timeout, cancellation, or exit.

## WebSocket Protocol (`/ws/sessions/{session_id}`)
Authenticate via `Authorization: Bearer <token>` header.

### Client -> Server Events
- `{"type": "send_message", "content": "...", "images": ["data:image/jpeg;base64,..."]}`
- `{"type": "steer", "content": "...", "mode": "queue" | "interrupt"}`
- `{"type": "cancel_steer", "steer_id": "uuid"}`
- `{"type": "approval_decision", "approval_id": "uuid", "decision": "approve" | "reject" | "approve_session"}`
- `{"type": "question_answer", "question_id": "uuid", "answer": "..."}`
- `{"type": "load_model", "model_id": "...", "context_length": 32768}`
- `{"type": "stop_generation"}`
- `{"type": "ping"}`

### Server -> Client Events
- `{"type": "status", "state": "idle" | "loading_model" | "thinking" | "streaming" | "waiting_approval" | "waiting_answer" | "running_tool", "detail": "..."}`
- `{"type": "model_load_progress", "model_id": "...", "progress": 0.65, "detail": "Loading 65%..."}`
- `{"type": "focus_updated", "focus": "..."}`
- `{"type": "plan_updated", "steps": [PlanStep, ...]}`
- `{"type": "steer_queued", "steer": QueuedSteer}`
- `{"type": "steer_applied", "steer_id": "uuid", "message": ChatMessage}`
- `{"type": "steer_cancelled", "steer_id": "uuid"}`
- `{"type": "message_created", "message": ChatMessage}`
- `{"type": "reasoning_delta", "message_id": "uuid", "delta": "..."}`
- `{"type": "content_delta", "message_id": "uuid", "delta": "..."}`
- `{"type": "tool_call_started", "message_id": "uuid", "tool_call": ToolCallItem}`
- `{"type": "tool_output_delta", "message_id": "uuid", "tool_call_id": "call_1", "delta": "..."}`
- `{"type": "approval_required", "message_id": "uuid", "approval": ApprovalRequest}`
- `{"type": "approval_cancelled", "approval_id": "uuid"}`
- `{"type": "question_required", "message_id": "uuid", "question": UserQuestion}`
- `{"type": "question_cancelled", "question_id": "uuid"}`
- `{"type": "tool_call_updated", "message_id": "uuid", "tool_call": ToolCallItem}`
- `{"type": "turn_completed", "message": ChatMessage}`
- `{"type": "error", "message": "..."}`
- `{"type": "pong"}`
