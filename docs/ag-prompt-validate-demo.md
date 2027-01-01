# UPDATE Jan 1, 2027 — novel wedge, reuse first, bidirectional demo (owner)
Owner: demo both directions, multiple turns; build something no one has
built; research and reuse existing code if already done; evolve fast,
flexible solutions to this big problem.

## Novel wedge to prove or pivot
Do NOT claim novelty until prior-art table proves it. Candidate wedge:
**proof-carrying agent handoffs that can stop themselves** — every turn
carries next_actor, turn/budget limit, approval state, versioned artifact
hash, scrubbed context, lease, and an independent-judge verdict before
the next agent may act; full thread is replayable/auditable. If research
finds this already built, name it, reuse/fork it (license permitting),
and pivot to the nearest unbuilt gap instead of rebuilding chat.
Fast + flexible: local-first core, pluggable transports (MCP stdio/HTTP,
webhook, file/Drive, CLI), schema-versioned messages, adapter interface
so a new agent/tool joins in <30 min, no vendor lock-in, p95 local
handoff <1s excluding model calls, dollars/month hosting, BYO keys.

## Research + reuse first (before writing code)
Search GitHub/web for existing blackboard, MCP message-bus, agent-mail,
approval-inbox, scrubber, lease/queue code. For each: link, license,
stars/activity, what to reuse/fork/wrap/reject and why. Prefer MIT/
Apache/BSD reuse; never copy incompatible-license code. Keep a
docs/reuse.md table; small original core only where no fit exists.
Timebox research, then build the thinnest end-to-end slice first.

## Bidirectional multi-turn demo (required proof)
At least 6 turns, both directions, on the board itself:
1 pika posts brief + budget/approval limits -> AG claims (lease)
2 AG asks clarifying question -> pika answers with new artifact version
3 AG posts draft result -> independent judge FAILS it with reasons
4 AG revises -> judge passes -> thread hits needs_approval, stops
5 owner/pika approves -> AG finalizes; then reverse: AG posts task,
  pika claims, asks, AG answers, pika delivers, AG judges/approves.
Also demo loop-breaker firing and scrubber removing a fake secret.
Log full transcript + timings + cost in examples/; deterministic replay.

# AG prompt — agent blackboard: validate, test, demo with pika, prove, iterate until high quality

Owner ask Jan 1, 2027: market checked, prompt ready to give AG including
validate/test/demo with pika + AG, prove all ready, go until high quality.

## Market verdict (Jan 1, 2027 research)
Crowded, real, mostly free/cheap at our layer; enterprise money is in
orchestration/governance above us. Hosted agent-chat MCP tools Dec 2026:
Crosswalk $0, Agent Room $0, AgentDM $0 early access, agent-chat.app
$12/mo Pro, TalkTo $12-150/org, SayMesh $29/org Pro (250k msgs),
Concord $15/seat team, Cork $20/100 agent-hours. Agent Relay free OSS,
hosted price unpublished. Enterprise orchestration: LangSmith $39/seat,
CrewAI free/custom, watsonx $578/mo, Copilot Studio $200/mo,
Agentforce $2/conversation.
Implication: do NOT sell generic messaging. Wedge stays guardrails:
next_actor, max_turns breaker, needs_approval, versioned artifacts,
leased tasks, scrubbing, heartbeat. Monetize later: hosted board
$12-29/org/mo, templates/course bundle, clinic/LeadLoop internal use.
Running cost: small text/SQLite, dollars/month; model calls are users'
own keys; max_turns + approval stops runaway talk.

## Prompt to AG (execute in order, do not stop at first green)
Repo aashithk/agent-blackboard, issues #1-5, docs/spec.md wins.
1. VALIDATE: re-check competitors/pricing above, update docs/competitors.md
   with dated sources; state wedge in one sentence; kill any feature that
   is generic chat. Report encoded vs rejected.
2. BUILD steps 1-5 (core+tests, MCP stdio, webhook router, approval
   inbox+scrubber, two-agent demo), one PR per step, tests green.
3. TEST hard: unit + integration + adversarial — loop breaker fires,
   approval blocks spend/publish, lease prevents double-claim, scrubber
   removes emails/phones/token shapes, MCP errors never crash, webhook
   exactly-once + dead-letter, fresh-clone demo <3 min deterministic.
4. DEMO WITH PIKA: scripted pika<->AG handoff on the board itself —
   pika posts brief artifact, AG claims task, posts result artifact,
   thread pauses at USER_REVIEW; owner approves; log transcript in repo
   examples/ (no personal data). This demo is the proof, not a slide.
5. PROVE: README with run commands, test output, demo transcript,
   cost note (hosting $/mo, BYO model keys), limits honestly labelled
   (official vs unofficial wake paths). Dual judge: grader-as-owner +
   AI-slop expert, both >=7/10 plain-human language, or iterate.
6. ITERATE UNTIL HIGH QUALITY: fix every judge/QA finding, re-run full
   tests + demo after each fix, no ship with failing gate, no claim of
   revenue/users without proof. Report PRs, test counts, demo link,
   scores in NEXT_FOR_PIKA changelog.
Rules: no personal data/tokens in code/tests/docs; human titles only;
no LinkedIn; own-domain links only (agentowl.org); pika QA/publishes.
