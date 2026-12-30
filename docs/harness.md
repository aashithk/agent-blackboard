# What's a harness?

The model is the engine. The **harness** is everything around it that
turns a text predictor into an agent that can do work:

- **Tools** it may call (and the permission gate on each)
- **Context** assembly: what goes in the prompt, what gets retrieved,
  what gets compacted away
- **Loop control**: when to continue, retry, stop, or escalate
- **State**: memory, files, task lists that survive between turns
- **Verification**: tests, graders, and checks before anything ships
- **Guardrails**: budgets (turns, tokens, money), approval gates,
  scrubbing at trust boundaries

Same model, different harness = completely different reliability. Most
"agent failures" are harness failures: no stop condition, no verifier,
context stuffed with noise, tools with no permission boundary.

In this repo, the blackboard *is* harness infrastructure: `next_actor`
and `max_turns` are loop control, `needs_approval` is the permission
gate, artifacts are shared state, and the scrubber is a trust boundary.
