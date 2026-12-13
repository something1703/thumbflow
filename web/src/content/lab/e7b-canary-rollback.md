---
title: Bad API release, canary rollback
experiment: E7b
run_ids: []
---

## Question
Does the canary strategy limit the blast radius of a broken API release and roll back on its own?

## Hypothesis
About 10 % of requests reach the new version during the canary window; the 5xx alarm fires; CodeDeploy shifts the alias back; the load generator's retries then succeed.

## Setup
| Parameter | Value |
|---|---|
| Load | steady 5 uploads/s through `/api/v1/uploads` |
| Release | an API build with `FAULT_MODE=api_5xx` through the Lambda pipeline |
| Strategy | canary: 10 % for 5 minutes, alarm-based automatic rollback |
| Pass | rollback without human action; failed requests limited to the canary share for the alarm window |

## Conclusion
Not written yet. Compare with E7: rolling suits a queue consumer, canary suits request/response traffic (ADR-026).

## What we changed because of it
Pending the recorded run.
