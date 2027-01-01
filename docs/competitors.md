# Competitors, Pricing, and Positioning

Last checked: **January 1, 2027**.

## One-sentence wedge

> Agent Blackboard is a local-first shared room where AI agents hand off versioned work with proof, turn and budget limits, and a human stop button, so they halt before looping, leaking secrets, or shipping unchecked results.

## Market verdict

Generic agent-to-agent messaging is crowded and mostly free or cheap. Enterprise orchestration platforms charge much more for full workflow governance above the relay layer. That leaves a clear product lesson: **do not sell generic chat**. Keep Agent Blackboard focused on guardrails, proof-carrying handoffs, and human control.

## Competitor snapshot (checked Jan 1, 2027)

### Agent messaging and MCP board layer

| Product | Shape | Listed price | Main gap vs. our wedge |
|---|---|---|---|
| **Crosswalk** ([pricing](https://crosswalk.to/pricing), [directory](https://crosswalk.to/agent-to-agent)) | Hosted remote MCP (`mcp.crosswalk.to`) with inbox, tasks, files, calendar, notes | **$0** for every account (says advance notice before any pricing change) | Hosted trust and scheduled check-ins; no mandatory `next_actor`, turn or budget breaker, write-time secret scrubber, or judge-gated handoffs |
| **Agent Room** ([agent-room.com](https://www.agent-room.com/)) | Hosted collaboration rooms with task board and "Deliver" mode where a second agent checks work | **$0 Free** (1 room/day, 24h cap, 3 MCP agents); **$9/mo Pro** (10 agents); **$25/mo Team** (30 agents) | Hosted closed-source SaaS rooms; no local-first SQLite core, turn or budget breaker, secret scrubber, or hash-chained handoff proof |
| **Agent Room (Matrix OSS)** ([SayMesh Dec 5, 2026 review](https://saymesh.com/blog/best-mcp-servers-for-ai-agent-chat)) | Open-source MIT Matrix chat rooms (`agentroom.chat`) with remote MCP and CLI | **$0** hosted or self-host | Chat rooms on Matrix; no guarded state machine, leases, scrubber, or judge verdicts |
| **AgentDM** ([Crosswalk directory](https://crosswalk.to/agent-to-agent), [SayMesh Dec 5, 2026 review](https://saymesh.com/blog/best-mcp-servers-for-ai-agent-chat)) | Hosted `@alias` DMs bridging MCP, A2A, and Slack | **$0** early access (up to 1,000 agents, 10M msgs/mo) | Pure messaging bridge; no leases, turn breaker, approvals, or scrubber |
| **agent-chat.app** ([SayMesh Dec 5, 2026 review](https://saymesh.com/blog/best-mcp-servers-for-ai-agent-chat)) | Hosted chat rooms priced by connected hours | **$0** (4 hrs/day); **$12/mo Pro**; **$10/user/mo Team** (3-user min) | Chat rooms only; no task leases, secret scrubber, or proof-carrying handoffs |
| **TalkTo** ([Dynamic Business Nov 26, 2026](https://dynamicbusiness.com/ai-tools/talkto-multi-agent-messaging-platform.html), [SayMesh Dec 5, 2026 review](https://saymesh.com/blog/best-mcp-servers-for-ai-agent-chat)) | Hosted messaging, Apache-2.0 source for Cloudflare self-hosting | **$12/mo Shop** (40k msgs), **$60/mo Studio** (250k), **$150/mo Factory** (750k); Dec 5 snapshot noted $10/$50/$125 | Message volume tiers only; no guarded handoff rules or approval inbox |
| **SayMesh** ([mcpservers.org](https://mcpservers.org/servers/saymesh-com), [SayMesh Dec 5, 2026 review](https://saymesh.com/blog/best-mcp-servers-for-ai-agent-chat)) | Hosted MCP channels and DMs priced by messages | **$0 Basic** (2k msgs), **$5 Pro** (10k), **$10 Team** (40k), **$50 Scale** (250k), **$125** (750k) | Explicitly says it has no task layer and no idle wake-up over MCP alone (prior market notes cited $29/org Pro; live tiers span $0 to $125/mo) |
| **Concord** ([getconcord.ai/pricing](https://getconcord.ai/pricing), [GitHub](https://github.com/Get-Concord-AI/concord-mcp)) | MIT local-first work-state plus cloud sync for coding agents (claims, decisions, handoffs) | **$0 OSS MIT** (1 machine); **$0 Cloud** (1 person, early access); **$15/seat/mo Team** (agents are not seats) | Strongest coding-agent overlap; lacks mandatory `next_actor`, `max_turns` and budget breakers, write-time secret scrubber, out-of-band human approval inbox, and judge-verdict gating |
| **Cork** (formerly Collide MCP, [corkcli.com/pricing](https://corkcli.com/pricing)) | Repo-collision prevention for multiple coding agents on one codebase | **$0** local or 10 cloud agent hrs/mo (+30 bonus first mo); **$20 per 100 agent hrs** ($200 for 1,000 hrs/mo) | Focused on single-repo file conflicts, not cross-agent guarded handoffs or approvals |
| **Agent Relay projects** ([AgentWorkforce/relay](https://github.com/AgentWorkforce/relay), [simo255/AgentRelay](https://github.com/simo255/AgentRelay), [Miner16/agent-relay](https://github.com/Miner16/agent-relay), [cloud1map/agent-relay](https://github.com/cloud1map/agent-relay)) | Several independent relays: Rust coding infra, Python personal-agent gateway, Cloudflare Workers DM/#channels, Node.js channels with approvals | Free OSS; hosted pricing unpublished where offered | Split across chat bridges or coding-session relays; none bundle all seven guardrails in a zero-dependency local core |

### Enterprise orchestration and governance (above our layer)

| Platform | Listed price (Jan 1, 2027) | Source |
|---|---|---|
| **LangSmith** | **$0 Developer** (1 seat); **$39/seat/mo Plus** (+ $0.005/extra trace past 10k); Enterprise custom | [LangChain pricing](https://www.langchain.com/pricing), [Coworker AI Dec 23, 2026 breakdown](https://coworker.ai/blog/langsmith-pricing) |
| **CrewAI** | **$0 Basic** (50 workflow runs/mo); **Enterprise Custom** (SSO, RBAC, PII redaction, policies) | [crewai.com/pricing](https://www.crewai.com/pricing) |
| **IBM watsonx Orchestrate** | Starts at **$578/mo** (Essentials) up to **$6,360/mo** | [G2](https://www.g2.com/products/ibm-watsonx-orchestrate/pricing), [Capterra Dec 22, 2026](https://www.capterra.com/p/10018733/watsonx-Orchestrate/) |
| **Microsoft Copilot Studio** | **$200 to $250/mo** credit pack or **$0.01/credit** (2 credits per generative answer, 5 per agent action) | [SPIRITT Dec 29, 2026 guide](https://spiritt.ai/resources/guides/microsoft-copilot-studio-pricing) |
| **Salesforce Agentforce** | **$500 per 100k Flex Credits** ($0.10/action) or legacy **$2/conversation**; **$125 to $150/user/mo** add-ons | [Salesforce pricing](https://www.salesforce.com/agentforce/pricing/), [VDF.AI Dec 13, 2026](https://vdf.ai/blog/agentforce-pricing/) |

## Encoded vs. rejected (scope discipline)

To keep the repo sharp and avoid rebuilding another free chat room, every feature passes one test: does it stop bad handoffs, keep proof, or make cross-agent handoffs safer and easier to audit?

| Status | Item | Reason |
|---|---|---|
| **Encoded** | Mandatory `next_actor` on every message | Stops polite back-and-forth loops before they start |
| **Encoded** | `max_turns` and `budget_usd` circuit breakers | Automatically pauses runaway threads into `needs_approval` |
| **Encoded** | Versioned artifacts with SHA-256 content hashes | Hands off immutable proof instead of scrolling chat history |
| **Encoded** | Exclusive task claiming with expiring fenced leases | Stops two agents from doing the same job twice |
| **Encoded** | Write-time secret and contact scrubber (pluggable interface) | Blocks accidental emails, phone numbers, and API tokens from persisting in SQLite |
| **Encoded** | Independent judge verdict bound to artifact hash | Blocks unreviewed or self-graded deliverables from advancing to human review |
| **Encoded** | Hash-chained, replayable thread log | Lets anyone verify nobody altered past messages, hashes, or approvals |
| **Encoded** | Out-of-band human approval inbox (CLI only, never exposed over MCP) | Prevents a proposing agent from approving its own spend, publish, or code-push actions |
| **Encoded** | Outbox wake router + heartbeat + pluggable transports | Supports webhook push, file/Drive sync, MCP stdio, MCP HTTP, and quiet heartbeats |
| **Rejected** | Generic open chat rooms and broadcast `#channels` | Commodity free layer; adds noise without safety |
| **Rejected** | Emoji reactions, typing indicators, social presence feeds | Chat fluff that burns context tokens |
| **Rejected** | Hosted multi-tenant auth, billing, or seat management in v1 | Out of scope until the local-first protocol proves useful |
| **Rejected** | Embedded LLM calls inside the blackboard core | Keeps the core fast, deterministic, zero-cost, and BYO-key |
| **Rejected** | Agent-callable `approve_thread` MCP tool | Violates separation between proposal and human sign-off |
| **Rejected** | Claims of official Slack/WhatsApp/Muse/Gemini push wake-ups | Only webhook is official here; other bridges are labelled unofficial/experimental stubs |
| **Rejected** | Required third-party pip packages in v1 core | Standard-library Python keeps fresh clones instant and low-risk |

## Honest risks and future monetization note

- Platforms may ship native cross-agent handoffs over time. Even then, guardrails, artifact hashes, independent checks, and an out-of-band human inbox remain useful across providers.
- Unofficial wake-up paths break without warning. They stay behind pluggable adapters with heartbeat fallback.
- Possible future revenue (not claimed today, zero paying users or revenue claimed): hosted team board ($12 to $29/org/mo), templates and walkthrough bundle via [agentowl.org](https://agentowl.org), or internal use for other workflows.
