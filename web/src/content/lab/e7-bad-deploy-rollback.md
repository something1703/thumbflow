---
title: Bad worker deploy, automatic rollback
experiment: E7
run_ids: []
---

## Question
Does a release that starts fine but fails every job roll back on its own?

## Hypothesis
The worker error-rate alarm fires within minutes of the bad revision taking traffic, ECS rolls the service back to the previous task definition, and the affected messages are retried rather than lost.

## Setup
| Parameter | Value |
|---|---|
| Load | steady 5 img/s |
| Release | an image built with `FAULT_MODE=fail_all`, deployed through the normal pipeline |
| Strategy | rolling: minimum healthy 100 %, maximum 200 %, circuit breaker and alarm rollback |
| Pass | rollback without human action; reconcile `lost = 0` |

## Conclusion
Not written yet. This report is completed after the recorded run (Phase 5D).

## What we changed because of it
Pending the recorded run.
