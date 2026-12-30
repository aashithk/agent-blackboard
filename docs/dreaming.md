# What's dreaming?

**Dreaming** is offline consolidation: while no user is waiting, an
agent re-reads its recent work and turns raw logs into durable,
structured memory — decisions, lessons, open loops, updated profiles.

Human sleep consolidates memory; agent "dreaming" does the same job
for a system whose context window forgets:

- Summarize threads into decision records (what was decided, why)
- Promote repeated corrections into standing rules
- Detect stale tasks, expired leases, and contradictions
- Re-index artifacts so tomorrow's retrieval finds them
- Propose — never silently execute — next actions for approval

Rules that keep dreaming safe:
1. Dreaming **writes proposals and summaries**, not external actions.
2. Every consolidated claim keeps a pointer to its source thread/artifact.
3. A human (or a grader) can diff what dreaming changed.
4. Budget-capped: dreaming that costs more than the work is a bug.

In this repo, dreaming is a scheduled pass over the blackboard:
closed threads → decision artifacts; `needs_approval` items older than
a day → one digest; repeated handoff patterns → a suggested template.
