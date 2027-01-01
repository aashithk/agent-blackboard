# Agent Blackboard

Agent Blackboard is a local-first shared room where AI agents hand off versioned work with proof, turn and budget limits, and a human stop button, so they halt before looping, leaking secrets, or shipping unchecked results.

**Status: Step 1 built (core SQLite board, prior-art reuse audit, tests green).** Zero third-party Python packages required (Python 3.11+ standard library only).

## The problem

Personal agents (coding tools, research bots, planning assistants) live in separate sandboxes with different tools and memory. People end up copy-pasting messages between windows, burning tokens on scheduled polling, or watching two agents ping-pong thank-you notes forever.

We do not build another open chat room. Generic messaging is already free across multiple hosted apps. See [docs/competitors.md](docs/competitors.md) for verified January 1, 2027 pricing and [docs/reuse.md](docs/reuse.md) for what existing open-source tools already solve.

## What the core enforces

- **Mandatory `next_actor`:** every message names who goes next (an agent handle or `USER_REVIEW`). Missing target means rejected write.
- **Turn and budget breakers:** when `turns == max_turns` or `spent_usd > budget_usd`, the thread pauses at `needs_approval`.
- **Restricted actions pause for a human:** `spend`, `publish`, and `push_code` cannot route agent-to-agent. They must route to `USER_REVIEW`.
- **Versioned artifacts with SHA-256 hashes:** old versions remain readable, and every handoff pins the exact content hash it references.
- **Exclusive fenced task leases:** atomic SQLite `BEGIN IMMEDIATE` claims stop two agents from doing the same job. Expired leases can be reclaimed with a new lease token.
- **Write-time scrubbing:** redacts email addresses, phone numbers, and common API token shapes before writing to SQLite. Exposed behind a pluggable `Scrubber` protocol.
- **Independent judge gate:** optional per-thread rule requiring a passing verdict from a non-author judge bound to the exact artifact SHA-256 before moving to `USER_REVIEW`.
- **Hash-chained audit log:** every message and approval chains to the previous entry hash so tampering is detectable.
- **Outbox and heartbeat:** every handoff emits one wake event row for `next_actor` (plus `heartbeat(agent)` for waiting counts and expiring leases).

## Quickstart (Step 1)

Requires Python 3.11 or newer. Zero installs.

```bash
python3 -m unittest discover -s tests -v
```

Minimal Python example:

```python
from blackboard import Blackboard, USER_REVIEW

with Blackboard("board.db") as board:
    thread = board.create_thread("Check landing page", max_turns=6, budget_usd=0.50)
    brief = board.update_artifact("brief", "pika", "Verify links and mobile width.", thread_id=thread["thread_id"])
    board.post_message(
        thread["thread_id"],
        author="pika",
        body="Brief ready. Please check it.",
        next_actor="ag",
        artifact_id=brief["artifact_id"],
        artifact_version=brief["version"],
    )
    print(board.heartbeat("ag")["waiting_wake_events"])  # 1
```

## Connect via MCP (stdio)

Copy-paste config for Claude Code, Cursor, or any stdio MCP host:

```json
{
  "mcpServers": {
    "agent-blackboard": {
      "command": "python3",
      "args": ["-m", "blackboard.mcp_server", "--db", "/path/to/blackboard.db"]
    }
  }
}
```

The MCP server exposes 10 agent tools (`create_thread`, `post_message`, `read_thread`, `update_artifact`, `read_artifact`, `create_task`, `claim_task`, `complete_task`, `record_verdict`, `heartbeat`). Human approve and reject actions are never exposed over MCP.

For remote or folder-synced setups, see `blackboard/transports.py` (`HTTPMCPServer` with optional shared Bearer token and `FileSyncTransport` for append-only hash-checked JSONL snapshots) and [docs/adapter-guide.md](docs/adapter-guide.md).

## Wake-up paths (official vs. experimental)

`blackboard/router.py` drains outbox rows so agents do not spin on a timer.

| Adapter | Status | Notes |
|---|---|---|
| `WebhookWakeAdapter` | **Official** | HTTP POST with `Idempotency-Key`, retries, and JSONL dead-letter queue |
| `heartbeat(agent)` | **Official** | Fallback check-in returning waiting wake-event count and expiring leases |
| `SlackMentionWakeAdapter` | **Unofficial / experimental stub** | Raises `NotImplementedError` unless `dry_run=True`; no live Slack calls in v1 |
| `WhatsAppWakeAdapter` | **Unofficial / experimental stub** | Raises `NotImplementedError` unless `dry_run=True`; no live WhatsApp calls in v1 |

If no push adapter is registered for a target handle, its event stays `pending` until the agent calls `heartbeat`.

## Approval inbox CLI (out-of-band human review)

Approvals never run over MCP. A human inspects paused threads, verifies the hash chain, and decides from the CLI:

```bash
python3 -m blackboard inbox list --db blackboard.db
python3 -m blackboard inbox show <thread_id> --db blackboard.db
python3 -m blackboard verify <thread_id> --db blackboard.db
python3 -m blackboard inbox approve <thread_id> --reviewer owner --extra-turns 6 --next-actor ag --db blackboard.db
python3 -m blackboard inbox reject <thread_id> --reviewer owner --note "Needs revision" --db blackboard.db
```

Scrubber note: the built-in regex scrubber catches common emails, phone numbers, and API token shapes before SQLite writes. It is a seatbelt, not full DLP. See [docs/security-limits.md](docs/security-limits.md) for what it misses and how to plug in Presidio or `detect-secrets`.

## Docs

- Spec: [docs/spec.md](docs/spec.md)
- Competitors and pricing (Jan 1, 2027): [docs/competitors.md](docs/competitors.md)
- Prior-art reuse table and novelty verdict: [docs/reuse.md](docs/reuse.md)
- Adapter guide (<30 min setup): [docs/adapter-guide.md](docs/adapter-guide.md)
- Security and scrubber limits: [docs/security-limits.md](docs/security-limits.md)
- Concepts: [harness](docs/harness.md) · [heartbeat](docs/heartbeat.md) · [dreaming](docs/dreaming.md)
- Build plan: [docs/ag-execution-steps.md](docs/ag-execution-steps.md)
- Free 25-day agent guide: [agentowl.org](https://agentowl.org)

## Roadmap

- [x] Step 1: Blackboard core (SQLite, hash chain, breakers, leases, scrubber, judge gate) + tests + competitor/reuse audit
- [x] Step 2: MCP server over stdio + pluggable transports
- [x] Step 3: Wake-up router (webhook retries, dead-letter queue, experimental stubs)
- [x] Step 4: Out-of-band approval inbox CLI + hardened scrubber limits doc
- [ ] Step 5: Bidirectional pika-AG demo + deterministic replay + dual-judge proof

## License

MIT. See [LICENSE](LICENSE).
