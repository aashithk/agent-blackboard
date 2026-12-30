# AG execution steps

Owner direction / QA / publishing stays with pika. AG executes these
steps in order, one PR per step, tests green before merge. Each step
maps to one GitHub issue with the same number.

## Step 1 — Blackboard core + tests (issue #1)
Python 3.11+, stdlib only, SQLite. Implement per `docs/spec.md`:
threads/messages/artifacts/tasks/outbox, `next_actor` required,
`max_turns` breaker → `needs_approval`, approval reopen, artifact
versioning, exclusive task claim with lease, scrubber on write,
heartbeat + outbox drain. Ship the acceptance tests in spec.md.
**Done when:** `python3 -m unittest discover -s tests -v` green.

## Step 2 — MCP server over stdio (issue #2)
Newline-delimited JSON-RPC: `initialize`, `tools/list`, `tools/call`
for the 8 tools in spec.md. Errors return `isError: true`, never crash
the loop. Include a copy-paste client config example in README.
**Done when:** a scripted client round-trips create_thread →
post_message → read_thread against a temp DB.

## Step 3 — Wake-up router: webhook adapter (issue #3)
Drain outbox → POST JSON to a configured webhook URL with retry +
dead-letter file. Slack-mention and WhatsApp adapters are stubs behind
the same interface, clearly labelled unofficial/experimental.
**Done when:** local receiver gets exactly one wake per handoff in test.

## Step 4 — Approval inbox + scrubber hardening (issue #4)
CLI/page listing `needs_approval` threads with approve/reject; expand
scrubber tests (emails, phones, token-shaped strings); document limits.
**Done when:** approval flow covered by tests; no raw contact strings
persist in DB in test fixtures.

## Step 5 — Two-agent demo + video artifact (issue #5)
Scripted demo: research agent posts brief artifact → coding agent
claims task, posts result → `USER_REVIEW` approval. Recordable in
under 3 minutes, deterministic, no live accounts needed.
**Done when:** `examples/demo.py` runs clean from a fresh clone.

## Rules for every step
- No personal data, names, emails, or tokens in code, tests, or docs.
- Human titles only in anything viewer-facing; no internal codes.
- README updated in the same PR as the feature it describes.
- Report encoded vs rejected if a step's spec can't be met as written.
