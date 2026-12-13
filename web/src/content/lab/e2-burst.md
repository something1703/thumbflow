---
title: Burst with the required scaling policy
experiment: E2
run_ids: [e2-burst-01]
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
Pass. 1,220 uploads were accepted from a 1,500-image burst at concurrency 64 (the other 280 gave up after four retries on HTTP 429/503 and were never accepted) and all 1,220 ended DONE: 0 lost. The first scale-out came 3.5 min after the first message, the first task ran at 3.8 min, capacity went 0 -> 8 -> 10 tasks, the queue drained at 5.2 min (about 14.2 images/s while draining) and the service was back at 0 tasks at 11.0 min. Processing p50/p95 was 0.9 s / 1.5 s; end-to-end p95 of 4.5 min is dominated by the scale-from-zero delay and the malware scan (the gate was on). Compute cost: $0.0075 per 1,000 images. The bottleneck was the upload edge, not the workers: the account Lambda concurrency limit of 10 produced 503s and the API stage throttle produced 429s.

## What we changed because of it
Nothing in the pipeline. Recorded the Lambda concurrency quota (10, new-account default) as a limitation in the README and the project report; the fix is a quota increase, which needs the account owner.
