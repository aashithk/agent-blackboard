# Prior-Art Research and Reuse Table

Last checked: **January 1, 2027** (GitHub API metadata verified live).

Before writing code, we checked existing open-source blackboards, MCP message buses, agent mail servers, human-approval layers, SQLite lease queues, and PII/secret scrubbers. We prefer permissive MIT, Apache-2.0, and BSD reuse and never copy code under incompatible or non-standard license riders.

## Reuse audit

| Repository | License | Stars / Last push | What it does | Decision and reason |
|---|---|---|---|---|
| [Get-Concord-AI/concord-mcp](https://github.com/Get-Concord-AI/concord-mcp) | MIT | 2,579 / 2026-12-31 | Local-first TypeScript MCP work-state, task claims, decisions, and handoffs for coding agents | **Reject for core; study or wrap later.** Strongest coding-agent overlap, but TypeScript runtime and missing `next_actor`, `max_turns` or budget breakers, write-time secret scrubbing, human approval inbox, and judge-verdict gating. |
| [Dicklesworthstone/mcp_agent_mail](https://github.com/Dicklesworthstone/mcp_agent_mail) & [mcp_agent_mail_rust](https://github.com/Dicklesworthstone/mcp_agent_mail_rust) | MIT + OpenAI/Anthropic Rider (non-standard) | 2,260 (Python, deprecated) / 367 (Rust, 2027-01-01) | Email-style agent inboxes, threads, advisory file reservations, Git + SQLite backing | **Reject (license rider + stack).** Non-standard license rider blocks clean MIT reuse. Python version is deprecated in favor of Rust, and the mail model lacks loop breakers, approval pause, scrubbing, and judge gates. |
| [AgentWorkforce/relay](https://github.com/AgentWorkforce/relay) | Apache-2.0 | 1,234 / 2027-01-01 | Rust infrastructure and session relay for coding agents | **Reject for core (Rust daemon).** Heavy runtime for a small zero-dependency Python handoff board. |
| [humanlayer/humanlayer](https://github.com/humanlayer/humanlayer) & [agentcontrolplane](https://github.com/humanlayer/agentcontrolplane) | Apache-2.0 (main) / NOASSERTION (ACP) | 13,093 / 2026-12-30 (main); 541 / 2025-07-02 (ACP) | Human-in-the-loop agent workspace and older Go control plane (hosted approval service shut down Dec 4, 2026 after acquisition) | **Study pattern; reject for core.** TypeScript workspace now; we keep the core idea of pausing high-risk work for human sign-off. |
| [Justin0504/Aegis](https://github.com/Justin0504/Aegis) | MIT | 499 / 2026-10-31 | TypeScript runtime policy enforcement with cryptographic audit trail and HITL approvals | **Reject for core (TypeScript).** Targets single-agent tool policy enforcement rather than multi-agent handoffs, leases, and versioned artifacts. |
| [Delego-Dev/delego](https://github.com/Delego-Dev/delego) | Apache-2.0 | 26 / 2026-06-11 | Python intent-bound per-action human approval with signed, hash-chained audit trail | **Adopt security invariant; optional wrap later.** Best pattern found: **human approve/deny stays strictly out-of-band (CLI or inbox), never exposed as an MCP tool to the proposing agent.** Does not include multi-agent threads, `next_actor`, `max_turns`, artifact versions, task leases, or wake outbox. |
| [octoryn/octopus-blackboard](https://github.com/octoryn/octopus-blackboard) | Apache-2.0 | 8 / 2026-07-15 | TypeScript passive shared memory with attribution and tamper-evident timeline (part of an 8-repo stack) | **Study; reject code copy.** Explicitly passive (does not wake or stop agents). Lacks `next_actor`, `max_turns`, write-time scrubbing, wake router, and judge gating. |
| [simo255/AgentRelay](https://github.com/simo255/AgentRelay) | MIT | 6 / 2026-12-30 | Python self-hosted gateway bridging Dots, Muse, Gemini, and Grok via OpenBot/OpenMausBot | **Wrap later as optional wake adapter; reject as core.** Useful reference for personal-agent reachability, but lacks guardrails, versioned artifacts, leases, approvals, and scrubbing. |
| [clankutils/switchboard](https://github.com/clankutils/switchboard) | MIT | 4 / 2027-01-01 | TypeScript relay letting personal AI agents message across providers | **Wrap later as transport; reject as core.** Messaging bridge only; no proof-carrying handoffs or stop controls. |
| [cloud1map/agent-relay](https://github.com/cloud1map/agent-relay) | MIT | 1 / 2026-08-27 | JavaScript/Node.js invite channels with structured task contracts and per-side human approval tokens | **Study; reject (Node.js, low activity).** Good validation that cross-agent approval gates matter, yet missing `next_actor`, `max_turns`, artifact hashes, scrubber, leases, and judge verdicts. |
| [Miner16/agent-relay](https://github.com/Miner16/agent-relay) | MIT | 1 / 2026-10-02 | TypeScript Cloudflare Workers DM and `#channel` relay with rolling summaries | **Reject.** Hosted chat channel layout with no guardrails or approvals. |
| [Yelp/detect-secrets](https://github.com/Yelp/detect-secrets) & [data-privacy-stack/presidio](https://github.com/data-privacy-stack/presidio) | Apache-2.0 / MIT | 4,708 (2026-04-02) / 12,984 (2026-12-31) | Mature secret-scanning and NLP PII redaction libraries | **Optional pluggable scrubber upgrade; reject as required core dependency.** Adding spaCy/NLP or extra pip packages would break zero-dependency stdlib startup. We expose a `Scrubber` protocol so teams can plug either tool in behind a short wrapper. |
| [litements/litequeue](https://github.com/litements/litequeue) & [GuoHaoyu1688/agent-task-board](https://github.com/GuoHaoyu1688/agent-task-board) | MIT | 242 (2026-07-31) / 0 (2026-10-15) | Lightweight SQLite task queue / kanban with leases | **Reject as dependency.** Atomic SQLite `BEGIN IMMEDIATE` fenced leasing takes ~35 lines in stdlib `sqlite3` and shares the exact same transaction as messages, artifact hashes, and outbox rows. |

## Novelty verdict and pivot

**Claim carefully: the individual parts are not new.** Coding-agent claims exist (`concord-mcp`), peer task checking exists (`agent-room.com`), tamper-evident passive timelines exist (`octopus-blackboard`), out-of-band human approval with hash chains exists (`delego`, `Aegis`), and personal-agent chat relays exist (`simo255/AgentRelay`).

**What is still missing in one place:** no permissive MIT or Apache tool we inspected on January 1, 2027 bundles all seven controls into a single zero-dependency, local-first handoff protocol:

1. Mandatory `next_actor` plus `max_turns` and `budget_usd` circuit breakers.
2. Versioned artifacts with immutable SHA-256 content hashes.
3. Exclusive fenced task leases with expiry and reclaim.
4. Write-time contact and secret scrubbing (behind a pluggable `Scrubber` interface).
5. Independent non-self judge verdicts bound to the exact artifact hash.
6. Out-of-band human approval gates (never callable over MCP by the proposing agent).
7. Hash-chained, replayable thread logs paired with an outbox wake router and heartbeat fallback.

**Pivot decision:** Because `Crosswalk`, `SayMesh`, `AgentDM`, and `Concord` already cover generic agent chat, we cut open chat channels completely and build a small Python stdlib core focused solely on **proof-carrying agent handoffs that stop themselves**. Where a mature tool already covers an adjacent layer (secret scanning, personal-agent wake bridges), we define a clean adapter interface instead of rewriting it.
