# YouTube ↔ GitHub link plan

Yes: build in public on GitHub, link from YouTube. The repo is the
artifact; the video is the story; agentowl.org is the home base.

## Per video
- **Description, first 3 lines:** one-line promise → repo link →
  free 25-day guide at agentowl.org. Repo link is a *specific* deep
  link (doc or release), not just the repo root, when the video covers
  one concept (harness / heartbeat / dreaming each have a doc page).
- **Pinned comment:** a question for viewers + repo link. Vary wording
  per video; no raw link on Shorts (not clickable) — Shorts use the
  Related Video link to the long, link lives in the long's description.
- **Chapters** named as pain phrases, matching doc headings so viewers
  can jump video ↔ doc.
- **End screen / playlist:** "Agent Blackboard build" series playlist;
  each step's video links the next step's issue.

## Per repo change
- README roadmap checkboxes update as steps merge; each merged step
  gets a release tag (`v0.1-core`, `v0.2-mcp`, …) the video can pin to,
  so viewers clone exactly what the video showed.
- Issues are written viewer-readable: title = outcome, body = why +
  done-when. They double as the public build log.

## Guardrails
- Own domains only for lead capture (agentowl.org); GitHub is for code.
- No personal data in repo, issues, or demo fixtures.
- Packaging gates apply: hero object/face, ≤4 thumbnail words, title
  adds stakes/curiosity — the repo name never substitutes for a hook.
