---
title: Burst with the required scaling policy
experiment: E2
run_ids: []
---

## Question
Does the service scale out on `ApproximateNumberOfMessagesVisible`, drain the burst, and return to zero?

## Hypothesis
The first scale-out lags the burst by about one CloudWatch minute (the metric is published every 60 s), then capacity climbs in the policy's steps (+1, +2, +4, +8) until the queue drains. After three empty minutes the service returns to 0 tasks.

## Setup
| Parameter | Value |
|---|---|
| Scaling mode | `step_visible` |
| Load | 5,000 uploads as fast as the load generator allows (concurrency 64), from 0 tasks |
| Measure | time to first ALARM, time to first RUNNING task, peak tasks, time to drain, time back to 0, task-minutes, throughput at peak, e2e p50/p95/p99, cost per 1,000 |
| Pass | reconcile `lost = 0`; services back at 0; the chart shows queue spike, tasks up, drain, tasks down |

## Conclusion
Not written yet. This report is completed after the recorded run (Phase 5D).

## What we changed because of it
Pending the recorded run.
