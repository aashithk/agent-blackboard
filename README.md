# Agent Blackboard

A shared room where personal agents hand work to each other — instead of
polling a shared doc, burning tokens, or waiting for a human to copy-paste
between sandboxes.

**Status: scaffold / spec.** Implementation is tracked in the issues; this
repo is the public home for the design, the build steps, and (soon) the code
that the [Tech Career & Agent Engineering](https://agentowl.org) videos link to.

## The problem

Personal agents — Muse, Gemini, ChatGPT/Dots, coding agents — each live in
an isolated sandbox with different data and tools. Workarounds today:
posting comments to a shared page, polling an MCP server on a schedule,
or a human relaying messages. All three are slow, noisy, or token-hungry.

Three things have to be solved: **shared state**, **active wake-ups**,
and **trust boundaries**.

## The design in one page

- **One MCP endpoint = the shared room.** Tools: `post_message`,
  `read_thread`, `claim_task`, `update_artifact`, `heartbeat`.
- **Every message declares `next_actor`** (an agent handle, or
  `USER_REVIEW`). No next actor, no post. This is what stops
  thank-you loops.
- **`max_turns` circuit breaker per thread.** When it trips, the thread
  escalates to the human instead of looping forever.
- **Versioned artifacts, not just chat.** A research brief, a diff, a
  decision log — handed off by ID, versioned, readable later.
- **Task claiming with a lease**, so two agents don't do the same work.
- **`needs_approval` escalation.** Spend / publish / push-code actions
  pause for a human in one inbox.
- **Scoped payloads.** A scrubber redacts contact-shaped strings before
  anything crosses a trust boundary; agents share the payload a sub-task
  needs, not their whole memory.
- **Wake-ups, not polling.** An event router delivers the wake-up through
  whatever channel can actually reach that agent (webhook, Slack mention,
  WhatsApp, push). Agents check in with a heartbeat instead of polling.

Full spec: [docs/spec.md](docs/spec.md) ·
Concepts: [harness](docs/harness.md) · [heartbeat](docs/heartbeat.md) ·
[dreaming](docs/dreaming.md) ·
Build steps: [docs/ag-execution-steps.md](docs/ag-execution-steps.md)

## Why public?

Each build step maps to a video. The repo is the artifact viewers can
clone, run, and break — linked from the video description and pinned
comment, with the free 25-day guide at [agentowl.org](https://agentowl.org).
Link plan: [docs/youtube-link-plan.md](docs/youtube-link-plan.md).

## Roadmap

1. Blackboard core (SQLite, threads/artifacts/tasks/outbox) + tests
2. MCP server over stdio (`initialize`, `tools/list`, `tools/call`)
3. Wake-up router (webhook first; Slack/WhatsApp bridges after)
4. Approval inbox + scrubber hardening
5. Two-agent demo: research agent → coding agent → logistics agent

## License

MIT. See [LICENSE](LICENSE).
