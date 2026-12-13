# E9 — Gate on
Run IDs: e9-gate-on-01        Git SHA: 6311bb4924fa        Date: 2026-12-13

## Question
TODO(agent): the question, from docs/05-experiments.md.

## Hypothesis
TODO(agent): what we expected, written before reading the numbers.

## Setup
<!-- report:begin setup -->
| Parameter | e9-gate-on-01 |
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
<!-- report:end setup -->

## Result
<!-- report:begin result -->
![timeline](./img/e9-gate-on-01-timeline.svg)

![latency](./img/e9-gate-on-01-latency.svg)

![outcomes](./img/e9-gate-on-01-outcomes.svg)

| Metric | Run 1: e9-gate-on-01 |
|---|---|
| images accepted | 469 |
| done / rejected / failed | 469 / 0 / 0 |
| lost (reconcile) | 0 |
| first alarm after load | 315.2 s |
| first scale action | 315.4 s |
| first new task running | 337.7 s |
| peak visible messages | 469 |
| peak desired / running tasks | 8 / 8 |
| drain time | 420 s |
| scale-in (empty to 0 tasks) | 342 s |
| task-minutes (wasted, est.) | 47.57 (43.6) |
| throughput peak / avg | 7.77 / 1.62 img/s |
| e2e p50 / p95 / p99 | 248,023 / 268,223 / 269,970 ms |
| cost estimate | 0.0066 USD |
| cost per 1,000 images | 0.0141 USD |

Cost is an estimate (Fargate task-seconds x published prices), not billing data.
<!-- report:end result -->

## Conclusion
TODO(agent): what actually happened, with the numbers above.

## What we changed because of this
TODO(agent): ADRs or config changed, or "nothing".

## Reproduce
```
make record RUN=e9-gate-on-01 &    # samples until the system is idle, then uploads runs/e9-gate-on-01/
make load RUN=e9-gate-on-01 SHAPE=burst ARGS=""
wait && make reconcile RUN=e9-gate-on-01 && make report RUN=e9-gate-on-01
```
