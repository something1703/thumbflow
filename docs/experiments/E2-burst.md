# E2 — Burst
Run IDs: e2-burst-01        Git SHA: 6311bb4924fa        Date: 2026-12-13

## Question
TODO(agent): the question, from docs/05-experiments.md.

## Hypothesis
TODO(agent): what we expected, written before reading the numbers.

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
TODO(agent): what actually happened, with the numbers above.

## What we changed because of this
TODO(agent): ADRs or config changed, or "nothing".

## Reproduce
```
make record RUN=e2-burst-01 &    # samples until the system is idle, then uploads runs/e2-burst-01/
make load RUN=e2-burst-01 SHAPE=burst ARGS=""
wait && make reconcile RUN=e2-burst-01 && make report RUN=e2-burst-01
```
