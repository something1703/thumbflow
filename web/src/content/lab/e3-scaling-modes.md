---
title: Required metric versus backlog per task
experiment: E3
run_ids: []
---

## Question
How does step scaling on raw visible messages compare with target tracking on backlog per task?

## Hypothesis
The raw-depth step policy over-provisions during steady load, because it keeps adding tasks every cooldown while any message is visible. Backlog per task holds a steadier task count.

## Setup
| Parameter | Value |
|---|---|
| Load | identical for both modes: a 3,000-image burst, then 10 minutes of steady 5 img/s |
| Runs | two per mode |
| Measure | time to scale out, peak tasks, wasted task-minutes, drain time, e2e p95 in the steady phase, cost per 1,000 |

## Conclusion
Not written yet. The recommendation is recorded in ADR-006 after the runs.

## What we changed because of it
Pending the recorded runs.
