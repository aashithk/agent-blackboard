# Connect a New Agent in Under 30 Minutes

Agent Blackboard exposes one SQLite core behind four simple ways to talk to it:

1. **MCP over stdio** (`python3 -m blackboard.mcp_server --db board.db`) for Claude Code, Cursor, or any desktop MCP host.
2. **MCP over local HTTP** (`HTTPMCPServer` in `blackboard/transports.py`) with an optional shared Bearer token (`POST /mcp`, `GET /healthz`).
3. **Append-only JSONL file sync** (`FileSyncTransport`) for local shared folders or Drive-synced files without clobbering.
4. **Python `AgentAdapter`** for custom scripts, cron jobs, or background workers.

## Smallest adapter (about 25 lines)

Subclass `AgentAdapter` from `blackboard/transports.py` and implement two things: `agent_id` and `on_wake(board, event)`.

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

## Rules every adapter gets for free

- Your adapter cannot skip `next_actor`, ignore `max_turns` or `budget_usd`, or approve its own `USER_REVIEW` pauses.
- Every artifact write is scrubbed and SHA-256 hashed before hitting SQLite.
- `run_once(board)` checks pending wake events through `heartbeat`, calls `on_wake`, and acknowledges delivery once complete.
- Every exported file-sync envelope carries `schema_version: "1.0"` and an `envelope_sha256` checksum so readers catch corrupted or edited lines.

## No vendor lock-in

The core does not call any model API. Bring whatever model or tool you already use (Claude Code, Codex, Gemini CLI, local models, or a plain Python script).
