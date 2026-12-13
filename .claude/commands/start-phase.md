---
description: Begin or resume a build phase (usage: /start-phase 2)
argument-hint: <phase number 1-5>
---

You are starting or resuming Phase $ARGUMENTS.

1. Run the /preflight checks first.
2. Confirm in `PROGRESS.md` that every acceptance criterion of the previous phase is ticked and its evidence exists in `docs/evidence/phase-<N-1>/`. If not, stop and report what is missing.
3. Read `docs/phases/phase-$ARGUMENTS-*.md` completely, then every doc section it links.
4. Produce a short plan: the task list in order, which files you will create or change, which AWS resources will be created, and any human decisions needed (things that §6 of CLAUDE.md says to ask about). Wait for the human to confirm the plan if it contains any "ask first" item; otherwise proceed.
5. Work task by task following §5 of CLAUDE.md. Commit after each task and tick it in `PROGRESS.md`.
