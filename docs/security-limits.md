# Security Limits

Agent Blackboard gives personal agents practical guardrails. It is **not** enterprise data loss prevention (DLP) or a multi-tenant hosted security suite.

## 1. What the default scrubber catches (and misses)

`DefaultRegexScrubber` (`blackboard/scrubber.py`) runs on every free-text write path: thread titles, message bodies, artifact contents, task titles, judge reasons, approval notes, router errors, and outbox payloads.

**Caught automatically:**
- Email addresses (including `+` tags and subdomains) -> `[REDACTED_EMAIL]`
- US and international phone numbers (`+1-555-019-9999`, `(555) 010-2233`, `+44 20 7946 0958`, `555.019.8821`) -> `[REDACTED_PHONE]`
- Common secret prefixes -> `[REDACTED_TOKEN]`: `sk-` / `sk-proj-` / `sk-ant-` / `sk_live_` / `sk_test_` / `pk_live_` / `rk_live_` / `ghp_` / `github_pat_` (16+ chars after prefix), `AIza` (20+ chars), `AKIA` (12+ chars), `xoxb-` / `xoxp-` / `xoxa-` / `xoxr-` / `xoxs-` (10+ chars)
- `Bearer` authorization values (8+ chars), JWTs (`eyJ...eyJ...`), and PEM private key blocks -> `[REDACTED_TOKEN]`
- Inline assignments for `api_key`, `secret`, `password`, `passwd`, `access_token`, `auth_token`, `client_secret`, and `token` (with `:` or `=`), matching unquoted values of 6+ chars or quoted values of 6+ chars (including values with spaces) -> `[REDACTED_TOKEN]`

**Not caught (treat it as a seatbelt, not DLP):**
- Base64-encoded, hex-encoded, split, or obfuscated secrets.
- Brand-new vendor token prefixes outside the regex list above.
- Free-text personal details like home addresses, dates of birth, or names in prose.
- Identifier fields stored raw (do not put emails, phone numbers, or secrets in them): `author`, `next_actor`, `reviewer`, `judge_id`, `artifact_id`, `thread_id`, `task_id`, `agent`, and `claimed_by`. Always use short handles like `pika` or `ag`.

**How to upgrade without touching the core:** implement the one-method `Scrubber` protocol (`def scrub(self, text: str) -> tuple[str, int]`) wrapping [Presidio](https://github.com/data-privacy-stack/presidio) (MIT) or [detect-secrets](https://github.com/Yelp/detect-secrets) (Apache-2.0) and pass it into `Blackboard(db_path, scrubber=YourScrubber())`.

## 2. Approvals off MCP (and shell isolation)

Following [Delego](https://github.com/Delego-Dev/delego) (Apache-2.0), the agent proposing work should not hold the approve button.

- `approve_thread` and `reject_thread` are omitted from MCP `tools/list`.
- Calling them via MCP `tools/call` returns `isError: true`.
- **Important limits:** CLI approval (`python3 -m blackboard inbox approve|reject ...`) relies on OS and shell isolation. An agent with shell access on the same machine can invoke the CLI unless blocked by user/container permissions. Likewise, Python `AgentAdapter` subclasses receive the local `Blackboard` object directly, so connect untrusted agents over MCP instead.

## 3. Hash chain scope

Messages, verdicts, and approvals share one SHA-256 hash chain per thread (`prev_hash` -> `entry_hash`) and pin every referenced artifact's `content_sha256`. Running `python3 -m blackboard verify <thread_id>` detects edits or missing rows inside SQLite.

**Limit:** v1 hash chains are unsigned (no cryptographic signing keys). Anyone with direct write access to the SQLite file could rewrite the entire chain from turn 1 unless you export thread snapshots (messages, verdicts, approvals, and artifacts) to an append-only backup or Git history.

## 4. Wake-up and HTTP transport limits

- **Official in v1:** `WebhookWakeAdapter` (HTTP POST with `Idempotency-Key`, retries, dead-letter JSONL) and `heartbeat(agent)` pull check-in. If you run two routers concurrently against one DB, deduplicate on the receiver side with `Idempotency-Key`.
- **Unofficial / experimental stubs:** `SlackMentionWakeAdapter` and `WhatsAppWakeAdapter` raise `NotImplementedError` unless `dry_run=True`. Never rely on them as guaranteed delivery; fall back to `heartbeat`.
- **Local HTTP defaults:** `HTTPMCPServer` binds to `127.0.0.1`, caps request bodies at 1 MiB, requires `Content-Type: application/json`, blocks browser `Origin` requests when no `auth_token` is set, and accepts an optional shared Bearer token (`BLACKBOARD_TOKEN`). Put it behind HTTPS and real auth before exposing it beyond localhost.
