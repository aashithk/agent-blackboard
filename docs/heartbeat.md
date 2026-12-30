# What's a heartbeat?

A **heartbeat** is a cheap, periodic check-in an agent makes to say
"I'm alive, here's my status, what is waiting for me?" — instead of
polling a board every minute or being woken for every message.

Why it matters:
- **Polling burns tokens.** An agent that wakes hourly to ask "anything
  new?" pays full context cost for mostly "no."
- **Push isn't always possible.** Cloud personal agents sleep between
  tasks; only some platforms expose a real wake-up channel.
- **Heartbeat is the middle path.** One small call returns liveness,
  waiting wake-event count, and claimed-task leases about to expire.

Design here: `heartbeat(agent)` returns waiting wake events from the
outbox. The router pushes when it can; the heartbeat catches everything
else on the agent's own schedule. Leases + heartbeats together answer
"is that agent stuck, dead, or just asleep?" — the question every
multi-agent system eventually has to answer.
