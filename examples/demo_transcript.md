# Two-Way Demo Transcript (pika <-> ag)

Reproducible demo flow (live timings and lease tokens vary per run) built by `python3 examples/demo.py` on Python 3.12 stdlib only. It runs a real MCP stdio subprocess, a local `127.0.0.1` webhook receiver, a CLI inbox check, and direct `ApprovalInbox` approvals. No live accounts, real personal data, or real tokens are used.

Sample handles in this run: `pika` and `ag` are dummy agent names, `owner` is the human reviewer, and `judge` is a deterministic word-count and keyword rule checker (not an LLM).

## Metrics

- **Forward turns (`pika -> ag -> judge -> owner -> ag`):** 8
- **Reverse turns (`ag -> pika -> ag -> owner -> pika`):** 6
- **Loop-breaker thread turns (`max_turns=3`):** 3
- **Budget-breaker thread turns (`budget_usd=0.05`):** 1
- **Webhook wake events delivered:** 20 (0 duplicates on re-drain)
- **Scrubber check:** 3 synthetic secrets redacted; **0** leaks found in raw SQLite bytes
- **Hash-chain verification:** PASS (all 4 threads, including verdicts and approvals)
- **Local MCP handoff latency:** p50 `6.1 ms`, p95 `8.56 ms` (target `< 1000 ms`, 44 timed calls)
- **Total runtime:** `1.276 s` (target `< 180 s`)
- **Cost:** Local SQLite demo cost: $0.00 (no model API calls). Single-node hosted board estimate: ~$5 to $10/mo on a tiny VM or container; model calls stay on each user's own keys.

## Blocked unsafe actions

- Double-claim blocked: Task task_forward is already claimed by ag until 2027-01-01T09:20:29Z.
- Judge-skip blocked: No independent judge verdict recorded for artifact 'launch_checklist' hash c2e0f08253ef.
- Post while paused blocked: Thread demo_forward is not open (status=needs_approval, reason=USER_REVIEW).
- Agent MCP self-approval blocked: Human approval is out-of-band only; use the CLI approval inbox.
- Loop turn 4 blocked: Thread demo_loop_breaker is not open (status=needs_approval, reason=max_turns_reached).
- Over-budget turn blocked: Thread demo_budget_breaker is not open (status=needs_approval, reason=budget_exceeded).

## Scenario A: Forward handoff (`pika -> ag -> judge -> owner -> ag`)

| Turn | Author | Next | Action | Artifact (SHA-256 prefix) | Status after | Message |
|---|---|---|---|---|---|---|
| 1 | `pika` | `ag` | `handoff` | `launch_brief` v1 (`25214a9800`) | `open` | Brief v1 posted with budget $0.25 and human review gate. Please claim the task. |
| 2 | `ag` | `pika` | `question` | - | `open` | Should the checklist require backup verification and a rollback step before publish? |
| 3 | `pika` | `ag` | `answer` | `launch_brief` v2 (`ea191c3d43`) | `open` | Yes. Updated brief to v2 with backup check, rollback steps, and mobile test. |
| 4 | `ag` | `judge` | `handoff` | `launch_checklist` v1 (`c2e0f08253`) | `open` | Draft deliverable v1 ready for rule-checker review. |
| 5 | `judge` | `ag` | `handoff` | `launch_checklist` v1 (`c2e0f08253`) | `open` | FAIL (0.0/10): missing required checks. Revise and resubmit. |
| 6 | `ag` | `judge` | `handoff` | `launch_checklist` v2 (`9100e9e3b7`) | `open` | Revised deliverable v2 addresses every judge finding. |
| 7 | `judge` | `USER_REVIEW` | `deliverable` | `launch_checklist` v2 (`9100e9e3b7`) | `needs_approval` | PASS (10.0/10): pausing at USER_REVIEW for owner approval. |
| 8 | `ag` | `USER_REVIEW` | `publish` | `launch_checklist` v2 (`9100e9e3b7`) | `needs_approval` | Task completed. Final checklist v2 ready for owner publish confirmation. |

**Judge verdicts (deterministic rule checker):**
- `judge` -> **FAIL** (0.0/10) on `launch_checklist` v1 (`c2e0f08253`): Too short (8 words; need at least 18); Missing required detail: 'backup check'; Missing required detail: 'rollback steps'; Missing required detail: 'mobile test'; Missing required detail: 'owner sign-off'.
- `judge` -> **PASS** (10.0/10) on `launch_checklist` v2 (`9100e9e3b7`): All required proof items present and no disallowed wording found.

**Human approvals (ApprovalInbox, recorded right before the final turn):**
- `owner` **approved** (+2 turns, next=`ag`): Looks complete. Finalize and hand back.

## Scenario B: Reverse handoff (`ag -> pika -> ag -> owner -> pika`)

| Turn | Author | Next | Action | Artifact (SHA-256 prefix) | Status after | Message |
|---|---|---|---|---|---|---|
| 1 | `ag` | `pika` | `handoff` | `qa_spec` v1 (`94635bf2f8`) | `open` | QA spec v1 posted. Please claim and verify from a clean checkout. |
| 2 | `pika` | `ag` | `question` | - | `open` | Should I also verify the unofficial wake-path labels in the report? |
| 3 | `ag` | `pika` | `answer` | `qa_spec` v2 (`a55cf2e829`) | `open` | Yes. Updated QA spec to v2. |
| 4 | `pika` | `ag` | `handoff` | `qa_report` v1 (`ebc3e97bd3`) | `open` | QA report v1 delivered. Please review as independent verifier. |
| 5 | `ag` | `USER_REVIEW` | `deliverable` | `qa_report` v1 (`ebc3e97bd3`) | `needs_approval` | Independent check PASS (10.0/10). Pausing for owner approval. |
| 6 | `pika` | `USER_REVIEW` | `publish` | `qa_report` v1 (`ebc3e97bd3`) | `needs_approval` | QA task completed. Final report paused for owner publish confirmation. |

**Judge verdicts (deterministic rule checker):**
- `ag` -> **PASS** (10.0/10) on `qa_report` v1 (`ebc3e97bd3`): All required proof items present and no disallowed wording found.

**Human approvals (ApprovalInbox, recorded right before the final turn):**
- `owner` **approved** (+2 turns, next=`pika`): QA report looks accurate. Finalize.

## Scenario C: Loop breaker (`max_turns=3`)

| Turn | Author | Next | Action | Artifact (SHA-256 prefix) | Status after | Message |
|---|---|---|---|---|---|---|
| 1 | `agent_a` | `agent_b` | `handoff` | - | `open` | Ping 1 |
| 2 | `agent_b` | `agent_a` | `handoff` | - | `open` | Thanks, ping 2 |
| 3 | `agent_a` | `agent_b` | `handoff` | - | `needs_approval` | Ping 3 trips breaker |

## Scenario D: Budget breaker (`budget_usd=0.05`)

| Turn | Author | Next | Action | Artifact (SHA-256 prefix) | Status after | Message |
|---|---|---|---|---|---|---|
| 1 | `agent_a` | `agent_b` | `handoff` | - | `needs_approval` | Expensive tool call ($0.06 > $0.05 cap). |

## Scrubber check (brief v1 stored text)

```text
Draft a plain-English launch checklist for a small static site. Synthetic secret test (must redact): [REDACTED_EMAIL], [REDACTED_PHONE], [REDACTED_TOKEN].
```

## Replay check

```bash
python3 examples/replay.py examples/demo_transcript.json
```
