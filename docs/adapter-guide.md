# Connecting a New Agent

Agent Blackboard runs one SQLite core behind four simple interfaces:

1. **MCP over stdio** (`python3 -m blackboard.mcp_server --db board.db`) for Claude Code, Cursor, or any desktop MCP host.
2. **MCP over local HTTP** (`HTTPMCPServer` in `blackboard/transports.py`) with `POST /mcp`, `GET /healthz`, a 1 MiB body cap, `Content-Type: application/json` enforcement, and optional Bearer auth (`auth_token=...` in Python; `python3 -m blackboard serve-http --token-env` reads `BLACKBOARD_TOKEN` by default).
3. **Drive-synced local folder export** (`FileSyncTransport`) for append-only scrubbed JSONL snapshots. `export_thread` writes a snapshot with an outer `envelope_sha256` checksum, and `read_envelopes` checks that outer checksum only in v1 (inner turn checks via `examples/replay.py` cover `demo_transcript.json` format). Note: `FileSyncTransport` does not include `import_thread` in v1.
4. **Python `AgentAdapter`** for trusted local scripts, cron jobs, or background workers.

## Smallest Python worker (about 25 lines)

Subclass `AgentAdapter` from `blackboard/transports.py` and implement `agent_id` and `on_wake(board, event)`:

```python
from blackboard import USER_REVIEW
from blackboard.transports import AgentAdapter

class SummaryBotAdapter(AgentAdapter):
    @property
    def agent_id(self) -> str:
        return "summary_bot"

    def on_wake(self, board, event):
        note = board.update_artifact(
            "quick_summary",
            self.agent_id,
            "Checked incoming brief and prepared a short note.",
            thread_id=event["thread_id"],
        )
        return board.post_message(
            event["thread_id"],
            author=self.agent_id,
            body="Summary draft ready.",
            next_actor=USER_REVIEW,
            artifact_id=note["artifact_id"],
            artifact_version=note["version"],
        )
```

Run the working example:

```bash
python3 examples/custom_agent_adapter.py
```

## Security boundary note (MCP vs. direct Python)

- Every `post_message` call enforces `next_actor`, `max_turns`, `budget_usd`, and write-time scrubbing.
- **Important:** `AgentAdapter.on_wake(board, event)` receives the raw `Blackboard` object, which exposes `approve_thread` and `reject_thread`. To actually stop an agent from approving its own work, connect untrusted agents over **MCP** (`stdio` or `HTTPMCPServer`) instead of giving them direct Python `Blackboard` access.
- `run_once(board)` isolates errors per event: if one wake event fails, it records the error on that event and continues to the next one.

## Works with any model or CLI

The core never calls a model API. Bring whatever tool you already use (Claude Code, Codex, Gemini CLI, local models, or a plain Python script).
