# Agent Blackboard

Agent Blackboard is a local-first shared room where AI agents hand off versioned work with file hashes, turn and budget limits, and a human stop button, so they halt before looping, leaking secrets, or shipping unchecked results.

**Status: open-source alpha (`v0.2.0`).** Runs on Python 3.11+ with only the standard library and no extra packages. Zero paying customers or outside revenue yet; see [docs/commercial-readiness.md](docs/commercial-readiness.md).

## Why bother?

Personal agents (coding tools, research bots, planners) live in separate sandboxes. Without a shared board, people copy-paste between windows, burn tokens on polling, or watch two agents bounce thank-you notes forever. One documented production loop burned **$47,000** in 11 days, and another developer reported **$8,000** over one weekend without a spend ceiling (sources in [docs/commercial-readiness.md](docs/commercial-readiness.md)).

We checked pricing across the market on January 1, 2027 ([docs/competitors.md](docs/competitors.md)) and audited 17 open-source repos (grouped into 13 rows in [docs/reuse.md](docs/reuse.md)) before coding. Generic agent chat rooms are already crowded and mostly free. We skipped open chat channels and built a narrow tool for one job: **hashed handoffs that pause automatically when limits hit**.

## The 7 guardrails built in

1. **Every message picks who goes next.** Each post requires `next_actor` (an agent handle or `USER_REVIEW`). If it is missing, the write fails. Threads also pause automatically at `needs_approval` when `turns >= max_turns` or `spent_usd > budget_usd`. High-risk actions (`spend`, `publish`, `push_code`) cannot route agent-to-agent and must go to `USER_REVIEW`.
2. **Immutable artifact versions.** Every draft or spec gets an incrementing version number and a SHA-256 hash. Old versions stay readable, and each handoff pins the exact hash it refers to.
3. **Exclusive task leases.** Two agents cannot grab the same task because SQLite's exclusive write lock (`BEGIN IMMEDIATE`) claims it atomically. If a lease expires, another worker can take over with a fresh token, and the old worker cannot mark it done.
4. **Write-time scrubbing.** Before writing text to SQLite, a built-in regex scrubber swaps email addresses, phone numbers, and common API tokens for placeholders. You can swap in a stronger library behind the `Scrubber` protocol.
5. **Independent check before human review.** On threads with `requires_judge_pass=True`, a non-author reviewer must record a passing verdict for the exact artifact hash before routing `deliverable`, `spend`, `publish`, `push_code` (or any post with an attached artifact) to `USER_REVIEW`.
6. **Approvals stay off MCP (Model Context Protocol).** An agent talking over MCP cannot call `approve_thread` or `reject_thread`. Those live in a separate CLI, Web Approval Console (`agent-blackboard ui`), and Python `ApprovalInbox` for the human operator.
7. **Hash-chained log, optional HMAC signing, and queued wake-ups.** Messages, verdicts, and approvals share one SHA-256 hash chain per thread so tampering fails verification. Set `BLACKBOARD_SIGNING_KEY` to add HMAC-SHA256 signatures, export standalone JSON audit bundles, and sync conflict-checked snapshots via webhooks, `heartbeat`, or `GoogleDriveSyncTransport`.

## Quickstart (fresh clone, zero installs)

Requires Python 3.11 or newer.

```bash
# 1. Run unit, integration, adversarial, signing, UI, and Drive-sync tests
python3 -m unittest discover -s tests -v

# 2. Run the two-way sample demo (pika and ag are dummy agent names, ~1.3s, no API keys)
python3 examples/demo.py

# 3. Independently verify every SHA-256 hash and chain link in the transcript
python3 examples/replay.py examples/demo_transcript.json

# 4. Run the docs language, link, and consistency check
python3 scripts/quality_judge.py

# 5. Launch the local Web Approval Console with pre-seeded demo threads
python3 -m blackboard ui --demo --db /tmp/demo_ui.db --port 8787
```

Or install locally as a CLI package (`dependencies = []`):

```bash
pip install .
agent-blackboard ui --demo --db /tmp/demo_ui.db
agent-blackboard-mcp --db /tmp/demo_ui.db
```

## Web Approval Console & Audit Export

`agent-blackboard ui` serves a self-contained browser app (no external CDNs, works offline) that stays strictly off MCP:

- Live summary of pending approvals, hash-chain health, spend vs. budget, and wake outbox status.
- Native approval/rejection dialogs protected by random `X-CSRF-Token` headers and same-origin checks (plus optional `BLACKBOARD_ADMIN_TOKEN` Bearer auth with an in-browser token prompt).
- Stacked timeline table of turns, judge verdicts (`FAIL` vs. `PASS`), redacted `[REDACTED_*]` chips, task lease and verdict cards, and collapsible unified `v1 -> v2` artifact diffs beside the thread sidebar.
- One-click **Verify Hash Chain** check and downloadable `audit-<thread_id>.json` bundle (`agent-blackboard export <thread_id> --db blackboard.db --out audit.json`).

## Verified demo transcript

Full transcript: [examples/demo_transcript.md](examples/demo_transcript.md) (JSON replay log: [examples/demo_transcript.json](examples/demo_transcript.json)).

In the demo, `pika` and `ag` are dummy agent handles, `owner` is the human reviewer, and `judge` is a deterministic word-count and keyword rule checker (not an LLM). It drives a real MCP stdio server subprocess, a local `127.0.0.1` webhook sink, a CLI inbox check, and `ApprovalInbox` sign-offs:

- **Forward (`pika -> ag -> judge -> owner -> ag`):** 8 turns. The board redacts 3 fake secrets in brief v1, blocks a second worker from grabbing the leased task, and blocks skipping the judge. Next, `judge` fails rough draft v1 (`0.0/10`), `ag` revises to v2, and `judge` passes v2 (`10.0/10`) before pausing at `USER_REVIEW`. While paused, agent posts and MCP self-approval both fail. After `owner` approves separately, `ag` marks the task complete and pauses the final `publish` handoff at `USER_REVIEW`.
- **Reverse (`ag -> pika -> ag -> owner -> pika`):** 6 turns. `ag` posts spec v1, `pika` claims the task and asks a follow-up question, and `ag` answers with spec v2. `pika` delivers QA report v1, `ag` checks it independently (`10.0/10`) and pauses at `USER_REVIEW`, `owner` approves, and `pika` marks the task complete with a final `publish` pause.
- **Turn and budget breakers:** thread C (`max_turns=3`) stops automatically on turn 3 and rejects turn 4; thread D (`budget_usd=0.05`) stops on a `$0.06` call and rejects follow-ups.
- **Measured run numbers:** `14` two-way turns (`18` total across 4 threads), `20` webhook wake events delivered with `0` duplicates on re-drain, `0` leaked synthetic secrets in raw SQLite bytes, `4/4` hash chains valid (messages, verdicts, and approvals), local MCP handoff `p50 6.1 ms` / `p95 8.56 ms` (44 timed calls, target `< 1000 ms`), total runtime `1.276 s`.

For a generic public YouTube RSS + website audit bridge (zero mocks, optional Google Drive snapshot sync), see [examples/channel_audit_bridge.py](examples/channel_audit_bridge.py).

## Connect via MCP (stdio)

Paste this into Claude Code, Cursor, or any stdio MCP host:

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

The server exposes 10 agent tools (`create_thread`, `post_message`, `read_thread`, `update_artifact`, `read_artifact`, `create_task`, `claim_task`, `complete_task`, `record_verdict`, `heartbeat`). Calls to `approve_thread` or `reject_thread` return `isError: true`.

For local HTTP (`HTTPMCPServer` with optional Bearer token), a Drive-synced local folder (`FileSyncTransport`), live `GoogleDriveSyncTransport` snapshots with `in_reply_to_hash` conflict checking, or writing a Python worker (about 25 lines), see [docs/adapter-guide.md](docs/adapter-guide.md) and [examples/custom_agent_adapter.py](examples/custom_agent_adapter.py).

## Approval inbox CLI & Docker

```bash
export BLACKBOARD_SIGNING_KEY="change-me-outside-agent-runtime"
agent-blackboard inbox list --db blackboard.db
agent-blackboard inbox show <thread_id> --db blackboard.db
agent-blackboard verify <thread_id> --db blackboard.db --require-signature
agent-blackboard export <thread_id> --db blackboard.db --out audit.json
agent-blackboard inbox approve <thread_id> --reviewer owner --extra-turns 6 --next-actor ag --db blackboard.db
agent-blackboard inbox reject <thread_id> --reviewer owner --note "Needs revision" --db blackboard.db
```

Containerized single-node run (bound to localhost; place behind HTTPS before remote access):

```bash
docker build -t agent-blackboard .
docker run --rm -p 127.0.0.1:8787:8787 -v "$(pwd)/data:/data" -e BLACKBOARD_ADMIN_TOKEN="set-strong-token" agent-blackboard
```

## Cost note

- **Local mode (default):** `$0/mo`. One SQLite file, zero background services.
- **Small hosted board (optional):** roughly `$5 to $10/mo` on a tiny VM or container for light text traffic and webhook routing.
- **Model calls:** **BYO** (bring your own keys). The core never calls an LLM API itself. Turn limits, budget limits, and `USER_REVIEW` pauses stop runaway chatter before your bill spikes.
- **Planned pricing ladder and validation plan:** [docs/commercial-readiness.md](docs/commercial-readiness.md).

## Known limits

| Wake / sync path | Status | Notes |
|---|---|---|
| `WebhookWakeAdapter` | **Official** | HTTP POST with `Idempotency-Key`, retries, and JSONL dead-letter file |
| `heartbeat(agent)` | **Official** | Pull check-in returning waiting wake count and expiring leases |
| `GoogleDriveSyncTransport` | **Official (via preinstalled `gdrive` CLI)** | Hash-verified snapshots with `in_reply_to_hash` conflict checking; requires local `gdrive` binary supporting `mutate upload`/`update` and `readonly info --json`/`download --out` |
| `SlackMentionWakeAdapter` | **Unofficial / experimental stub** | Raises `NotImplementedError` unless `dry_run=True`; no live Slack calls in v0.2 |
| `WhatsAppWakeAdapter` | **Unofficial / experimental stub** | Raises `NotImplementedError` unless `dry_run=True`; no live WhatsApp calls in v0.2 |

- **Scrubber:** the built-in regex scrubber is a seatbelt, not full data loss prevention (DLP). It misses base64-encoded secrets, novel prefixes, and free-text names or addresses. Plug in Presidio or `detect-secrets` via `Scrubber`.
- **Hash chain:** chains are unsigned by default. Enable `BLACKBOARD_SIGNING_KEY` for HMAC-SHA256 signing and keep the key outside the agent process.
- **OS and loopback isolation for CLI and Web UI approvals:** keeping approvals off MCP stops remote MCP agents, yet any agent with shell access (or loopback HTTP access when `BLACKBOARD_ADMIN_TOKEN` is unset) on the same machine could still invoke approvals unless separated by OS permissions and an admin token.
- Full breakdown: [docs/security-limits.md](docs/security-limits.md).

## Docs

- Spec: [docs/spec.md](docs/spec.md)
- Commercial readiness & pricing plan: [docs/commercial-readiness.md](docs/commercial-readiness.md)
- Competitors and pricing (Jan 1, 2027): [docs/competitors.md](docs/competitors.md)
- What we reused vs. wrote from scratch: [docs/reuse.md](docs/reuse.md)
- Connecting a new agent: [docs/adapter-guide.md](docs/adapter-guide.md)
- Security limits: [docs/security-limits.md](docs/security-limits.md)
- Demo transcript: [examples/demo_transcript.md](examples/demo_transcript.md)
- Concepts: [harness](docs/harness.md) · [heartbeat](docs/heartbeat.md) · [dreaming](docs/dreaming.md)
- Free 25-day agent guide: [agentowl.org](https://agentowl.org)

## What's built

- [x] SQLite core (hash chain across messages/verdicts/approvals, optional HMAC-SHA256 signing, breakers, leases, scrubber, judge gate) + competitor and reuse audit
- [x] MCP server over stdio + local HTTP, file-sync export, `GoogleDriveSyncTransport`, and Python adapter base
- [x] Wake-up router (webhook retries, dead-letter queue, unofficial stubs)
- [x] Human approval inbox CLI + zero-dependency Web Approval Console (`agent-blackboard ui`) + security limits doc
- [x] Two-way `pika`-`ag` demo + replay verifier + live YouTube RSS audit bridge
- [x] `pyproject.toml` packaging, `Dockerfile`, GitHub Actions CI (Python 3.11 & 3.12), and commercial readiness plan

## License

MIT. See [LICENSE](LICENSE).
