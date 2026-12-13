# E9 — Gate on
Run IDs: e9-gate-on-01        Git SHA: 6311bb4924fa        Date: 2026-12-13

## Question
With the GuardDuty malware gate on, is a malicious upload rejected and unreadable, and what does the gate cost clean images?

## Hypothesis
EICAR is rejected as MALWARE without a worker ever downloading it and the tag-based bucket policy denies reads even to an administrator; clean images still all reach DONE, with the scan adding seconds, not minutes.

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
Pass. EICAR uploaded through the public API was REJECTED/MALWARE (scan THREATS_FOUND) about 2 s after upload and an administrator GetObject returned AccessDenied (docs/evidence/phase-4/gate-eicar.txt). In a 500-image burst with the gate on, 469 were accepted (31 got API 429) and all 469 ended DONE: 0 lost. Processing p50/p95 was 0.94 s / 1.76 s. End-to-end p95 of about 4.5 min is dominated by scaling from zero tasks, not by the scan. Cost: $0.014 per 1,000 images.

## What we changed because of this
Documented that GuardDuty only scans objects uploaded after the protection plan is active and that S3 notification changes take minutes to propagate; uploads made during that window stayed in PROCESSING until redriven.

## Reproduce
```
make record RUN=e9-gate-on-01 &    # samples until the system is idle, then uploads runs/e9-gate-on-01/
make load RUN=e9-gate-on-01 SHAPE=burst ARGS=""
wait && make reconcile RUN=e9-gate-on-01 && make report RUN=e9-gate-on-01
```
