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
- **Important limits:** CLI approval (`agent-blackboard inbox approve|reject ...`) and the Web Approval Console (`agent-blackboard ui`) rely on OS and network isolation. An agent with shell access on the same machine can invoke the CLI unless blocked by user or container permissions. Likewise, Python `AgentAdapter` subclasses receive the local `Blackboard` object directly, so connect untrusted agents over MCP instead.
- **Web Approval Console controls:** `agent-blackboard ui` binds to `127.0.0.1` by default, sets a per-response nonce `Content-Security-Policy` (`default-src 'none'`, no `'unsafe-inline'`, `frame-ancestors 'none'`, `base-uri 'none'`, `connect-src 'self'`) and `nosniff` headers, rejects cross-origin `POST` requests, requires a random `X-CSRF-Token` on every state change, and supports an optional shared Bearer token (`BLACKBOARD_ADMIN_TOKEN`) with a browser token prompt when exposed behind HTTPS. Note that when `BLACKBOARD_ADMIN_TOKEN` is unset, any process with loopback HTTP access on the same machine can fetch `csrf_token` from `/api/overview` and post approvals.

## 3. Hash chain scope and optional HMAC signing

Messages, verdicts, and approvals share one SHA-256 hash chain per thread (`prev_hash` -> `entry_hash`) and pin every referenced artifact's `content_sha256`. Running `agent-blackboard verify <thread_id>` detects edits or missing rows inside SQLite.

**Default unsigned mode:** Without a signing key, anyone with direct write access to the SQLite file could rewrite the entire chain from turn 1 unless you export snapshots or audit bundles elsewhere.

**Optional HMAC-SHA256 mode:** Set `BLACKBOARD_SIGNING_KEY` (or pass `signing_key=` to `Blackboard(...)`) to write an `entry_sig` HMAC-SHA256 tag on every message, verdict, and approval, plus `bundle_hmac_sha256` on exported audit bundles. Keep the key outside the agent runtime so an agent with DB write access cannot forge a valid rewritten chain. Pass `--require-signature` to `agent-blackboard verify` to fail whenever signatures are absent or unverified. Note: HMAC tags cover message, verdict, and approval entries, not mutable `threads` metadata (`title`, `max_turns`, `budget_usd`) or `tasks` rows.

## 4. Wake-up, Drive sync, and HTTP transport limits

- **Official in v0.2:** `WebhookWakeAdapter` (HTTP POST with `Idempotency-Key`, retries, dead-letter JSONL), `heartbeat(agent)` pull check-in, and `GoogleDriveSyncTransport` (hash-verified JSON snapshots with `in_reply_to_hash` conflict checking wrapping a preinstalled `gdrive` CLI binary supporting `mutate upload`/`update` and `readonly info --json`/`download --out`; tested with a stubbed runner in unit tests and verified live). If you run two routers concurrently against one DB, deduplicate on the receiver side with `Idempotency-Key`.
- **Unofficial / experimental stubs:** `SlackMentionWakeAdapter` and `WhatsAppWakeAdapter` raise `NotImplementedError` unless `dry_run=True`. Never rely on them as guaranteed delivery; fall back to `heartbeat`.
- **Local HTTP defaults:** `HTTPMCPServer` binds to `127.0.0.1`, caps request bodies at 1 MiB, requires `Content-Type: application/json`, blocks browser `Origin` requests when no `auth_token` is set, and accepts an optional shared Bearer token (`BLACKBOARD_TOKEN`). Put it behind HTTPS and real auth before exposing it beyond localhost.
