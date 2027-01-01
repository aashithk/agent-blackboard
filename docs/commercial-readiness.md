# Commercial Readiness & Pricing Plan

Last checked: **January 1, 2027**.

**Current status: early open-source alpha (`v0.2.0`). Zero paying customers and zero revenue yet.** This page lays out the real market pain, our pricing ladder, hosting math, and a two-week test to prove whether teams will pay before we build billing or hosted multi-tenancy.

## Why teams lose real money without this

Most developer chatter around multi-agent tools focuses on message speed. Real production bills come from missing stop buttons, bad tool retries, and unreviewed handoffs:

- **Runaway multi-agent loops:** One documented production incident burned **$47,000** over 11 days in an unbounded multi-agent loop ([Revenium, Nov 18, 2025](https://www.revenium.ai/post/multi-agent-systems-need-economic-guardrails); [Clyro forensic breakdown, Apr 2, 2026](https://clyro.dev/blog/the-47k-loop-a-complete-forensic-analysis/)). Another engineer reported **$8,000** in weekend Claude Opus charges with no spend ceiling ([Larridin, Nov 26, 2026](https://larridin.com/blog/ai-coding-spend-guardrails)).
- **Silent MCP failures:** Databricks reported that seven small MCP-server bugs burned roughly **$499,000/year** in wasted tokens across its agent fleet ([Databricks blog, Sep 1, 2026](https://www.databricks.com/blog/how-we-eliminated-1-million-year-wasted-ai-agent-spend-one-hour)).
- **Open gap after hosted approval tools shifted:** HumanLayer's hosted approval service was reported shut down on December 4, 2026 after acquisition ([ai.engineer profile](https://ai.engineer/orgs/humanlayer)). Teams still need a simple way to pause risky agent work for human sign-off.
- **High cost to build governance in-house:** Agency pricing guides put custom MCP servers with authentication and write controls at **$8,000 to $25,000+**, rising to **$35,000 to $90,000** across multiple write-enabled tools ([Reflekt Lab, Nov 12, 2026](https://reflektlab.ai/blog/mcp-server-cost/); [Launch Day Advisors, Nov 23, 2026](https://launchdayadvisors.com/guides/mcp-server-cost)).

Generic agent chat rooms already compete at **$0** (`Crosswalk`, `AgentDM`, `Agent Room` Matrix OSS). We do not sell chat volume. We sell the guardrail and audit layer that stops a `$5` task from turning into an `$8,000` weekend bill.

## Open-core pricing ladder

Solo builders need a free local tool they can trust and inspect. Small teams pay when they need shared remote approvals, hosted webhooks, and audit exports across machines.

| Tier | Price | What is included | Who it is for |
|---|---|---|---|
| **Local (MIT OSS)** | **$0/mo** | Full Python stdlib core, SQLite WAL, MCP stdio + local HTTP, off-MCP CLI and Web Approval Console (`agent-blackboard ui`), optional HMAC-SHA256 signing, Drive snapshot sync, JSON audit export | Solo devs and teams comfortable running their own machine or container |
| **Hosted Team Board** *(planned)* | **$19/org/mo** | Managed HTTPS MCP endpoint, remote human approval inbox with signed session auth, Slack and webhook wake alerts, conflict-checked handoffs, 30-day audit retention | Small teams running coding, content, or ops agents across 2 to 10 laptops or VMs |
| **Pro Audit** *(planned)* | **$49/org/mo** | 1-year exportable audit retention, SSO/RBAC, pluggable DLP scrubber presets (Presidio or `detect-secrets`), per-team spend ceilings, priority email support | Agencies and regulated teams handing off client-facing deliverables |

*Benchmarks used to set `$19/org/mo`:* `Concord` lists `$15/seat/mo` Team ([getconcord.ai/pricing](https://getconcord.ai/pricing)), `SayMesh` scales from `$5` to `$125/mo` by message count ([mcpservers.org](https://mcpservers.org/servers/saymesh-com)), `LangSmith` starts at `$39/seat/mo` Plus ([langchain.com/pricing](https://www.langchain.com/pricing)), and indie MCP builders report `$19/mo` as the practical entry tier when a free local option exists ([DEV Community, Apr 19, 2026](https://dev.to/whoffagents/pricing-an-mcp-server-in-2026-why-we-charge-19mo-when-the-market-average-is-0-nig)).

## Unit economics (hosting + BYO keys)

- **Core runs zero LLM calls.** Users bring their own model keys (BYO). We carry no runaway token cost on our bill.
- **Estimated compute per single-node board:** roughly **$5 to $10/mo** for light SQLite text traffic, webhook routing, and the Web Approval Console on a small VM or container.
- **Pooled multi-tenant hosting (at ~25 orgs on a small VM + backups):** roughly **$1 to $2/org/mo** in infrastructure cost before payment fees, leaving over **80% gross margin** at `$19/org/mo` once built. (Not yet achieved; zero paying orgs today.)

## What is ready to publish today vs. what still needs building

**Ready today (`v0.2.0`):**
- Zero-dependency installable package (`pyproject.toml`, `agent-blackboard`, `agent-blackboard-mcp`) and non-root `Dockerfile`.
- Off-MCP Web Approval Console (`agent-blackboard ui --demo`) with native approval modals, CSRF checks, live hash-chain verification, artifact `v1 -> v2` diffs, spend/turn meters, and downloadable JSON audit bundles.
- Optional HMAC-SHA256 entry signing (`BLACKBOARD_SIGNING_KEY`) that catches full-chain SQLite rewrites when the key stays outside the agent runtime.
- `GoogleDriveSyncTransport` with `in_reply_to_hash` conflict checking (requires a preinstalled local `gdrive` CLI binary) so asynchronous agents stop overwriting each other's shared files.
- Automated GitHub Actions CI across Python 3.11 and 3.12.

**Still needed before charging `$19/org/mo`:**
- Hosted multi-tenant TLS + user accounts (OAuth or SSO), automated encrypted backups, and Stripe checkout.
- Real live Slack and WhatsApp push adapters (both remain labeled unofficial stubs in `v0.2.0`).
- External audit logs shipped to write-once object storage.

## 14-day willingness-to-pay validation checklist

Do not build multi-tenant billing before proving demand:

1. Publish `v0.2.0` with a 90-second screen recording of a real two-agent workflow (not fake chat bubbles) stopping at `needs_approval`, rejecting a bad draft, verifying a hash chain, and exporting an audit bundle.
2. Put a simple waitlist / `$19/mo` founding-team pre-order link on [agentowl.org](https://agentowl.org).
3. Run **5 design-partner installs** with solo builders or small agencies who already run 2+ MCP agents (Claude Code, Cursor, Codex, or custom bots) and log the exact failure each board caught.
4. **Go/no-go gate after 14 days:** build the hosted `$19/org/mo` tier if at least **2 teams** commit to paying (paid pre-order or signed trial) OR **5 teams** run it weekly on real tasks. Otherwise keep it open-source and fix the core problem.
