---
description: Run a phase's acceptance criteria and save the evidence (usage: /verify-phase 2)
argument-hint: <phase number 1-5>
---

Verify Phase $ARGUMENTS against `docs/phases/phase-$ARGUMENTS-*.md`, section "Acceptance criteria".

For each criterion:
1. Run the exact verification command(s) listed (or the closest equivalent if a name changed — note it).
2. Save the raw output to `docs/evidence/phase-$ARGUMENTS/<NN>-<short-name>.txt` (or `.json` / `.png`). Redact nothing sensitive because nothing sensitive should be in the output; if a credential ever appears, stop and tell the human.
3. Mark PASS or FAIL with a one-line reason.

Then write `docs/evidence/phase-$ARGUMENTS/SUMMARY.md` with a table of criteria, result and evidence file, and update the phase gate line in `PROGRESS.md`.

A phase passes only if **every** criterion passes. Do not mark a criterion PASS on reasoning alone — it needs command output or a recorded run. If something fails, list the smallest fix and ask whether to proceed with it.
