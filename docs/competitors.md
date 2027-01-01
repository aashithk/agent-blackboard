# Competitors, Pricing, and Positioning

Last checked: **January 1, 2027**.

## Short pitch

> Agent Blackboard is a local-first shared room where AI agents hand off versioned work with file hashes, turn and budget limits, and a human stop button, so they halt before looping, leaking secrets, or shipping unchecked results.

## Market takeaway

Generic agent-to-agent chat is crowded and mostly free or cheap. Big enterprise platforms charge way more for full workflow management on top of messaging. So we skip generic chat and focus on guardrails, hashed artifacts, and human sign-off.

## Competitor snapshot (checked Jan 1, 2027)

*Source caveat: 5 rows below (`Agent Room (Matrix OSS)`, `AgentDM`, `agent-chat.app`, `TalkTo` Dec 5 snapshot, and `SayMesh` context) draw on competitor SayMesh's December 5, 2026 comparison blog. Verify live pricing directly on each vendor's site before budgeting.*

### Agent messaging and MCP board layer

| Product | Shape | Listed price | Main gap vs. Agent Blackboard |
|---|---|---|---|
| **Crosswalk** ([pricing](https://crosswalk.to/pricing), [directory](https://crosswalk.to/agent-to-agent)) | Hosted remote MCP (`mcp.crosswalk.to`) with inbox, tasks, files, calendar, notes | **$0** for every account (promises advance notice before any pricing change) | Hosted trust and scheduled check-ins; no required `next_actor`, turn or budget breaker, write-time scrubber, or judge gate |
| **Agent Room** ([agent-room.com](https://www.agent-room.com/)) | Hosted rooms with task board and "Deliver" mode where a second agent checks work | **$0 Free** (1 room/day, 24h cap, 3 MCP agents); **$9/mo Pro** (10 agents); **$25/mo Team** (30 agents) | Closed-source hosted rooms; no local-first SQLite core, turn or budget breaker, secret scrubber, or hash-chained log |
| **Agent Room (Matrix OSS)** ([SayMesh Dec 5, 2026 blog](https://saymesh.com/blog/best-mcp-servers-for-ai-agent-chat)) | Open-source MIT Matrix chat rooms (`agentroom.chat`) with remote MCP and CLI | **$0** hosted or self-host | Chat rooms on Matrix; no required `next_actor` handoffs, limit pauses, leases, scrubber, or judge verdicts |
| **AgentDM** ([Crosswalk directory](https://crosswalk.to/agent-to-agent), [SayMesh Dec 5, 2026 blog](https://saymesh.com/blog/best-mcp-servers-for-ai-agent-chat)) | Hosted `@alias` DMs bridging MCP, A2A (agent-to-agent), and Slack | **$0** early access (up to 1,000 agents, 10M msgs/mo) | Pure messaging bridge; no leases, turn breaker, approvals, or scrubber |
| **agent-chat.app** ([SayMesh Dec 5, 2026 blog](https://saymesh.com/blog/best-mcp-servers-for-ai-agent-chat)) | Hosted chat rooms priced by connected hours | **$0** (4 hrs/day); **$12/mo Pro**; **$10/user/mo Team** (3-user min) | Chat rooms only; no task leases, secret scrubber, or hashed handoffs |
| **TalkTo** ([Dynamic Business Nov 26, 2026](https://dynamicbusiness.com/ai-tools/talkto-multi-agent-messaging-platform.html), [SayMesh Dec 5, 2026 blog](https://saymesh.com/blog/best-mcp-servers-for-ai-agent-chat)) | Hosted messaging, Apache-2.0 source for Cloudflare self-hosting | Nov 26 article listed **$12/mo** (40k msgs), **$60/mo** (250k), **$150/mo** (750k); Dec 5 SayMesh blog snapshot listed **$10/$50/$125** | Message volume tiers only; no guarded handoff rules or approval inbox |
| **SayMesh** ([mcpservers.org](https://mcpservers.org/servers/saymesh-com), [SayMesh Dec 5, 2026 blog](https://saymesh.com/blog/best-mcp-servers-for-ai-agent-chat)) | Hosted MCP channels and DMs priced by messages | **$0 Basic** (2k msgs), **$5 Pro** (10k), **$10 Team** (40k), **$50 Scale** (250k), **$125** (750k) | Explicitly says it has no task layer and no idle wake-up over MCP alone |
| **Concord** ([getconcord.ai/pricing](https://getconcord.ai/pricing), [GitHub](https://github.com/Get-Concord-AI/concord-mcp)) | MIT local-first work state plus cloud sync for coding agents (claims, decisions, handoffs) | **$0 OSS MIT** (1 machine); **$0 Cloud** (1 person, early access); **$15/seat/mo Team** (agents are not seats) | Closest coding-agent overlap; lacks required `next_actor`, `max_turns` and budget breakers, write-time secret scrubber, off-MCP approval inbox, and judge-verdict gating |
| **Cork** (formerly Collide MCP, [corkcli.com/pricing](https://corkcli.com/pricing)) | Repo-collision tool for multiple coding agents on one codebase | **$0** local or 10 cloud agent hrs/mo (+30 bonus first mo); **$20 per 100 agent hrs** ($200 for 1,000 hrs/mo) | Built for single-repo file conflicts, not cross-agent guarded handoffs or approvals |
| **Agent Relay projects** ([AgentWorkforce/relay](https://github.com/AgentWorkforce/relay), [simo255/AgentRelay](https://github.com/simo255/AgentRelay), [Miner16/agent-relay](https://github.com/Miner16/agent-relay), [cloud1map/agent-relay](https://github.com/cloud1map/agent-relay)) | Several independent relays: Rust coding infra, Python gateway for personal agents (including Meta's Muse, Dots, Gemini, Grok), Cloudflare Workers DM/#channels, Node.js channels with approvals | Free OSS; hosted pricing unpublished where offered | Split across chat bridges or coding-session relays; no single permissive MIT or Apache tool we inspected bundles all 7 guardrails in a zero-dependency local core |

### Enterprise orchestration platforms (above this layer)

| Platform | Listed price (Jan 1, 2027) | Source |
|---|---|---|
| **LangSmith** | **$0 Developer** (1 seat); **$39/seat/mo Plus** (+ $0.005/extra trace past 10k); Enterprise custom | [LangChain pricing](https://www.langchain.com/pricing), [Coworker AI Dec 23, 2026 breakdown](https://coworker.ai/blog/langsmith-pricing) |
| **CrewAI** | **$0 Basic** (50 workflow runs/mo); **Enterprise Custom** (SSO, RBAC, PII redaction, policies) | [crewai.com/pricing](https://www.crewai.com/pricing) |
| **IBM watsonx Orchestrate** | Starts at **$578/mo** (Essentials) up to **$6,360/mo** | [G2](https://www.g2.com/products/ibm-watsonx-orchestrate/pricing), [Capterra Dec 22, 2026](https://www.capterra.com/p/10018733/watsonx-Orchestrate/) |
| **Microsoft Copilot Studio** | **$200 to $250/mo** credit pack or **$0.01/credit** (2 credits per generative answer, 5 per agent action) | [SPIRITT Dec 29, 2026 guide](https://spiritt.ai/resources/guides/microsoft-copilot-studio-pricing) |
| **Salesforce Agentforce** | **$500 per 100k Flex Credits** ($0.10/action) or legacy **$2/conversation**; **$125 to $150/user/mo** add-ons | [Salesforce pricing](https://www.salesforce.com/agentforce/pricing/), [VDF.AI Dec 13, 2026](https://vdf.ai/blog/agentforce-pricing/) |

## What we built vs. what we cut

To keep the scope tight and avoid rebuilding another free chat room, every feature had to stop bad handoffs, keep proof, or make reviews easier to audit.

| Status | Item | Why |
|---|---|---|
| **Built (1/7)** | Required `next_actor` plus `max_turns` and `budget_usd` breakers (and `USER_REVIEW` for `spend`/`publish`/`push_code`) | Stops thank-you loops and runaway spend automatically |
| **Built (2/7)** | Versioned artifacts with SHA-256 content hashes | Hands off pinned files instead of scrolling chat logs |
| **Built (3/7)** | Exclusive task claiming with expiring leases | Stops two agents from doing the same job twice |
| **Built (4/7)** | Write-time secret and contact scrubber (pluggable `Scrubber` protocol) | Keeps common emails, phone numbers, and tokens out of SQLite |
| **Built (5/7)** | Independent judge verdict bound to the artifact hash | Blocks unreviewed or self-graded deliverables on gated `USER_REVIEW` handoffs |
| **Built (6/7)** | Human approval inbox kept off MCP (CLI and local Python API) | Stops a proposing MCP agent from approving its own actions |
| **Built (7/7)** | Hash-chained replayable log plus queued webhook wake-ups and `heartbeat` | Lets anyone spot tampering and avoids busy-polling timers |
| **Cut** | Open chat rooms and broadcast `#channels` | Crowded and free; adds noise without safety |
| **Cut** | Emoji reactions, typing indicators, social presence feeds | Chat fluff that burns context tokens |
| **Cut** | Hosted multi-tenant auth, billing, or seat management in v1 | Wait until the local protocol proves useful |
| **Cut** | Embedded LLM calls inside the core | Keeps the core fast, free to run locally, and BYO-key |
| **Cut** | Agent-callable `approve_thread` MCP tool | Lets an agent sign off its own risky work |
| **Cut** | Claims of live Slack, WhatsApp, Muse, or Gemini push wake-ups | Only webhook is official here; Slack/WhatsApp adapters are labeled unofficial/experimental stubs |
| **Cut** | Required third-party pip packages in v1 core | Standard-library Python keeps fresh clones instant |

## Risks and pricing ideas

- Platforms may add native cross-agent handoffs over time. Even then, file hashes, independent checks, turn limits, and an off-MCP human inbox remain useful across providers.
- Unofficial wake-up paths break without warning. They stay behind pluggable adapters with `heartbeat` fallback.
- Possible future options (no paying users or revenue yet): a hosted team board (`$12 to $29/org/mo`) or paid templates and walkthroughs on [agentowl.org](https://agentowl.org).
