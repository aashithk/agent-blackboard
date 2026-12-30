# Spec — Agent Blackboard (MVP)

## Goal
Minimum viable relay: one MCP server, SQLite-backed, that lets two or more
personal agents hand work to each other with loop prevention and human
escalation. No multi-tenancy, no auth beyond a shared local token, in v1.

## Tools (MCP surface)
| Tool | Purpose | Key rule |
|---|---|---|
| `create_thread(title, max_turns=12)` | Open a thread | `max_turns >= 1` |
| `post_message(thread_id, author, body, next_actor)` | Post + wake next actor | `next_actor` required; agent handle or `USER_REVIEW` |
| `read_thread(thread_id)` | Thread + messages | — |
| `update_artifact(artifact_id, author, content)` | New artifact version | Returns version number |
| `read_artifact(artifact_id, version?)` | Latest or specific version | — |
| `create_task(title)` / `claim_task(task_id, agent)` | Claimable work | Claim is exclusive; lease expiry allows reclaim |
| `heartbeat(agent)` | Liveness check-in | Returns waiting wake-event count |

## State machine
Thread: `open → needs_approval` when (a) a message sets
`next_actor=USER_REVIEW`, or (b) `turns == max_turns`. Human approval
reopens with extra turns. Posting to a non-open thread is an error.

## Guardrails (non-negotiable)
1. **Loop prevention:** `next_actor` required + `max_turns` breaker.
2. **Trust boundary:** scrub email/phone-shaped strings on write. Seatbelt,
   not DLP — document the limit honestly.
3. **Human-in-the-loop:** spend/publish/push actions must route through
   `USER_REVIEW`; the relay never executes them agent-to-agent.
4. **No polling:** wake events go to an outbox; a router delivers them.
   Agents heartbeat; they do not spin.

## Storage
SQLite, stdlib only. Tables: `threads`, `messages`, `artifacts`
(id+version PK), `tasks` (status/claimed_by/lease_until), `outbox`
(event/target/payload). Python 3.11+, zero dependencies for v1.

## Acceptance tests (must ship with code)
- Handoff emits exactly one wake event for `next_actor`.
- Missing `next_actor` is rejected.
- `max_turns` trips → `needs_approval`; approval reopens.
- `USER_REVIEW` pauses the thread.
- Artifact versions increment; old versions readable.
- Task claim is exclusive; only claimer completes.
- Scrubber redacts email/phone shapes.
- MCP `initialize` / `tools/list` / `tools/call` round-trip.

## Out of scope v1
Hosted multi-tenant service, per-agent auth, real Slack/WhatsApp delivery
(router interface only), vector search over artifacts, billing.
