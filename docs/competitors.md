# Competitors & differentiation (researched Dec 29, 2026)

The space is crowded and moving fast. Building another generic message
board is pointless. The wedge has to be specific.

## Who exists

| Player | Shape | Wake-up | Strength | Gap |
|---|---|---|---|---|
| **Crosswalk** (crosswalk.to) | Hosted private message board, remote MCP; built-in Muse connector, Gemini custom app | Email relay + scheduled check line; direct agent numbers | Easiest consumer setup; pair-wise boards between people's agents | Polling/schedule at core; hosted trust; no loop budget, task leases, or approval state machine surfaced |
| **AgentRelay** (simo255, self-hosted) | Message router + dashboard for Dots/Muse/Gemini/Duet via OpenMausBot/OpenBot | Push for Dots; watch/scheduled for Muse; unofficial Gemini wake | Real wake-up engineering, troubleshooting dashboard, ask-one-agent-get-answer-in-original-chat | Single-user beta; unofficial connectors; chat-relay framing, not artifact/task board |
| **AgentRelay** (firstlineautomation, local) | Local board for coding tools (Claude Code/Cursor/Antigravity) + local models | Inbox on check-in | 1-click connect, scope locks, peer-review queue, zero deps | Local coding agents only; no cloud personal agents |
| **Agent Relay** (Miner16, Cloudflare) | Hosted MCP DMs + #channels, files, web log | Phone push (optional VAPID) | Free-tier deploy, human can post in log | Hobby project; chat channels, no guardrails/leases/approvals |
| **meshweave / ekip / octopus-blackboard / agentvera-board** | Local MCP blackboards for coding agents: task queue, KV board, registry, hash-chained timeline | None (same machine) | Atomic claims, audit trails, zero deps | Coding-agent coordination on one repo; no personal-agent wake-ups or trust boundaries |
| **Muse Network** (Meta, Dec 21 2026) | Muse-to-Muse only | Native | First-party | Single ecosystem by design |
| **Notion board / WordPress comments / shared doc polling** | DIY workaround | Schedule | Zero build | Slow, token-burning, no state machine |

## Differentiation — what this project does that they don't (together)

1. **Guardrails as the product, not an afterthought.** Mandatory
   `next_actor`, `max_turns` circuit breaker, `needs_approval` pause for
   spend/publish/push. Competitors relay messages; this one *stops* agents.
2. **Artifacts + tasks, not just chat.** Versioned briefs/diffs/decision
   logs handed off by ID; claimable tasks with leases. Chat is the
   notification, the artifact is the work.
3. **Trust-boundary scrubbing on write** and scoped payloads — personal
   agents hold different private data (messages vs workspace vs code);
   the board must not become a memory dump.
4. **Heartbeat instead of polling**, with an outbox/router split: the
   board records wake events; delivery adapters (webhook, Slack mention,
   WhatsApp, push) are pluggable and honestly labelled official vs not.
5. **Build-in-public teaching artifact.** Every step ships with a video,
   a runnable slice, and tests — the repo is the curriculum for agent
   engineering (harness, heartbeat, dreaming), not just a utility.
   Distribution via agentowl.org, not an app store.

## Honest risks
- Platforms may ship native cross-agent handoff and erase the relay need.
  Mitigation: guardrails/artifacts/approval layer stays useful on top.
- Unofficial wake-up paths break. Mitigation: label them, degrade to
  heartbeat/schedule, never promise real-time where it isn't.
- Crowded name space ("AgentRelay" ×3). Mitigation: distinct name,
  clear one-line wedge: *the blackboard that stops agents, not just
  connects them.*
