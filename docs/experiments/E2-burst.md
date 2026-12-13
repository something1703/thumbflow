# E2 — Burst
Run IDs: e2-burst-01        Git SHA: 6311bb4924fa        Date: 2026-12-13

## Question
Does the live service scale out on `ApproximateNumberOfMessagesVisible`, drain a burst, and return to zero tasks without losing an image?

## Hypothesis
The first scale-out lags the burst by one to three CloudWatch minutes (SQS metrics are published once a minute), capacity then climbs in the policy steps until the queue drains, and the service returns to 0 tasks a few minutes after the drained alarm.

## Setup
<!-- report:begin setup -->
| Parameter | e2-burst-01 |
|---|---|
| scaling_mode | step_visible |
| malware_gate | 1 |
| chaos_hooks | 0 |
| private_networking | 0 |
| env | dev |
| max_tasks_live | 10 |
| git_sha | 6311bb4924fa |
| task_cpu | 512 |
| task_mem | 1,024 |
| task_arch | ARM64 |
| engine | vips |
| spec_version | 1 |
| worker_concurrency | 2 |
| experiment | E2 |
<!-- report:end setup -->

## Result
<!-- report:begin result -->
![timeline](./img/e2-burst-01-timeline.svg)

![latency](./img/e2-burst-01-latency.svg)

![outcomes](./img/e2-burst-01-outcomes.svg)

| Metric | Run 1: e2-burst-01 |
|---|---|
| images accepted | 1,220 |
| done / rejected / failed | 1,220 / 0 / 0 |
| lost (reconcile) | 0 |
| first alarm after load | 207.9 s |
| first scale action | 208.1 s |
| first new task running | 225.7 s |
| peak visible messages | 1,220 |
| peak desired / running tasks | 10 / 10 |
| drain time | 312 s |
| scale-in (empty to 0 tasks) | 348 s |
| task-minutes (wasted, est.) | 67.83 (58.32) |
| throughput peak / avg | 17.17 / 3.82 img/s |
| e2e p50 / p95 / p99 | 258,256 / 268,826 / 272,736 ms |
| cost estimate | 0.0091 USD |
| cost per 1,000 images | 0.0075 USD |

Cost is an estimate (Fargate task-seconds x published prices), not billing data.
<!-- report:end result -->

## Conclusion
Pass. 1,220 uploads were accepted from a 1,500-image burst at concurrency 64 (the other 280 gave up after four retries on HTTP 429/503 and were never accepted) and all 1,220 ended DONE: 0 lost. The first scale-out came 3.5 min after the first message, the first task ran at 3.8 min, capacity went 0 -> 8 -> 10 tasks, the queue drained at 5.2 min (about 14.2 images/s while draining) and the service was back at 0 tasks at 11.0 min. Processing p50/p95 was 0.9 s / 1.5 s; end-to-end p95 of 4.5 min is dominated by the scale-from-zero delay and the malware scan (the gate was on). Compute cost: $0.0075 per 1,000 images. The bottleneck was the upload edge, not the workers: the account Lambda concurrency limit of 10 produced 503s and the API stage throttle produced 429s.

## What we changed because of this
Nothing in the pipeline. Recorded the Lambda concurrency quota (10, new-account default) as a limitation in the README and the project report; the fix is a quota increase, which needs the account owner.

## Reproduce
```
make record RUN=e2-burst-01 &    # samples until the system is idle, then uploads runs/e2-burst-01/
make load RUN=e2-burst-01 SHAPE=burst ARGS=""
wait && make reconcile RUN=e2-burst-01 && make report RUN=e2-burst-01
```
