# E5 — Poison
Run IDs: e5-poison-01        Git SHA: 6311bb4924fa        Date: 2026-12-13

## Question
Are malformed inputs turned into a recorded result (REJECTED with a reason) instead of retries, and does a mixed batch still finish without losses?

## Hypothesis
Every undecodable file is REJECTED on its first attempt with the matching reason code, none reaches the DLQ, and the valid images in the same batch are unaffected.

## Setup
<!-- report:begin setup -->
| Parameter | e5-poison-01 |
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
| experiment | E5 |
<!-- report:end setup -->

## Result
<!-- report:begin result -->
![timeline](./img/e5-poison-01-timeline.svg)

![latency](./img/e5-poison-01-latency.svg)

![outcomes](./img/e5-poison-01-outcomes.svg)

| Metric | Run 1: e5-poison-01 |
|---|---|
| images accepted | 219 |
| done / rejected / failed | 195 / 24 / 0 |
| lost (reconcile) | 0 |
| first alarm after load | 177.1 s |
| first scale action | 177.3 s |
| first new task running | 200.5 s |
| peak visible messages | 219 |
| peak desired / running tasks | 8 / 8 |
| drain time | 12 s |
| scale-in (empty to 0 tasks) | 0 s |
| task-minutes (wasted, est.) | 40.27 (38.69) |
| throughput peak / avg | 6.5 / 0.83 img/s |
| e2e p50 / p95 / p99 | 221,311 / 229,035 / 230,289 ms |
| cost estimate | 0.0054 USD |
| cost per 1,000 images | 0.0276 USD |

Cost is an estimate (Fargate task-seconds x published prices), not billing data.
<!-- report:end result -->

## Conclusion
Pass. 200 valid images plus 30 malformed ones (5 each of six kinds); 219 accepted (one malformed upload gave up on HTTP 429). truncated.jpg and header-only.jpg -> REJECTED/CORRUPT; random-bytes.jpg and not-an-image.png -> REJECTED/UNSUPPORTED_FORMAT; a 20,000 x 20,000 pixel bomb -> REJECTED/TOO_MANY_PIXELS, refused before decoding. 195 DONE, 24 REJECTED, 0 failed, 0 lost, none in the DLQ. The WebP with a corrupted non-critical chunk still decoded, so libvips produced valid thumbnails for it (DONE): a finding about the corpus, not a loss. The crash -> DLQ -> redrive path was proven on real AWS in Phase 2 and in the E7 rehearsal (90 images redriven, all DONE).

## What we changed because of this
Nothing. Noted that corrupt-chunk.webp is decodable, so it is not a useful poison sample.

## Reproduce
```
make record RUN=e5-poison-01 &    # samples until the system is idle, then uploads runs/e5-poison-01/
make load RUN=e5-poison-01 SHAPE=burst ARGS=""
wait && make reconcile RUN=e5-poison-01 && make report RUN=e5-poison-01
```
