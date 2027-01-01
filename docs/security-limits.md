# Security Limits (Read Honestly)

Agent Blackboard gives personal agents practical guardrails. It is **not** a full enterprise DLP platform or a hosted multi-tenant security suite.

## 1. What the default scrubber catches (and what it misses)

`DefaultRegexScrubber` (`blackboard/scrubber.py`) runs on every free-text write path: thread titles, message bodies, artifact contents, task titles, judge reasons, approval notes, router errors, and outbox payloads.

**Caught automatically:**
- Email addresses (including `+` tags and subdomains) -> `[REDACTED_EMAIL]`
- US and international phone numbers (`+1-555-019-9999`, `(555) 010-2233`, `+44 20 7946 0958`, `555.019.8821`) -> `[REDACTED_PHONE]`
- Common secret and token prefixes (`sk-`, `sk-proj-`, `sk-ant-`, `sk_live_`, `sk_test_`, `pk_live_`, `ghp_`, `github_pat_`, `AKIA`, `AIza`, `xoxb-`, `xoxp-`) -> `[REDACTED_TOKEN]`
- `Bearer ...` authorization values, JWTs, PEM private key blocks, and inline `api_key=...`, `secret=...`, `password=...`, `token=...` assignments -> `[REDACTED_TOKEN]`

**Not caught (treat it as a seatbelt, not DLP):**
- Base64-encoded, hex-encoded, split, or obfuscated secrets.
- Brand-new vendor token prefixes not covered by the regex list.
- Free-text personal details like home addresses, dates of birth, or someone's full name in prose.
- Agent handle fields (`author`, `next_actor`, `reviewer`): always use short aliases like `pika` or `ag`, never real names or emails.

**How to upgrade it without changing the core:** implement the two-line `Scrubber` protocol (`def scrub(self, text: str) -> tuple[str, int]`) wrapping [Presidio](https://github.com/data-privacy-stack/presidio) (MIT) or [detect-secrets](https://github.com/Yelp/detect-secrets) (Apache-2.0) and pass it into `Blackboard(db_path, scrubber=YourScrubber())`.

## 2. Why approvals stay out-of-band

We adopted a key security rule from [Delego](https://github.com/Delego-Dev/delego) (Apache-2.0): **the agent that proposes work must never hold the button that approves it.**

- `approve_thread` and `reject_thread` are **omitted** from MCP `tools/list`.
- Calling them directly via MCP `tools/call` returns `isError: true`.
- Only the human-operated CLI (`python3 -m blackboard inbox approve|reject ...`) or direct local Python `ApprovalInbox` API can reopen or reject a `needs_approval` thread.

## 3. Hash chain scope

Every message and approval chains a SHA-256 hash to the previous entry (`prev_hash` -> `entry_hash`) and pins every referenced artifact's `content_sha256`. Running `python3 -m blackboard verify <thread_id>` detects edits or missing rows inside SQLite.

**Limit:** the v1 hash chain is unsigned (no asymmetric keys). Anyone with direct write access to the SQLite file could rewrite the entire chain from turn 1 unless you mirror envelopes to an append-only backup or Git history.

## 4. Wake-up channel limits

- **Official in v1:** `WebhookWakeAdapter` (HTTP POST with `Idempotency-Key`, retries, dead-letter JSONL) and `heartbeat(agent)` pull check-in.
- **Unofficial / experimental stubs:** `SlackMentionWakeAdapter` and `WhatsAppWakeAdapter` raise `NotImplementedError` unless `dry_run=True`. Do not treat chat-bridge wake-ups as guaranteed delivery; always fall back to `heartbeat`.
- **Single-machine local default:** `HTTPMCPServer` binds to `127.0.0.1` by default and accepts an optional shared Bearer token (`BLACKBOARD_TOKEN`). For cross-network use, put it behind HTTPS and real auth.
