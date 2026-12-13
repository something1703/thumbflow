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
Pass (rehearsal, not a recorded run). A worker release built to fail every job was deployed through the normal pipeline under a steady trickle. The error-rate alarm tripped, ECS logged "deployment failed: alarm detected" and rolled back to the previous task definition with no human action. 1,166 of 1,166 images ended DONE (90 of them via a DLQ redrive): 0 lost. Evidence: docs/evidence/phase-3/06-rollback.json.

## What we changed because of it
Nothing.
