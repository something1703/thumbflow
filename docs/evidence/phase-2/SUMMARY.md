# Phase 2 evidence — 2026-12-13, account 251929332238, ap-south-1

Produced by `tools/verify_phase2.sh` (all 17 PASS, `00-verify.txt`); criterion numbers follow `docs/phases/phase-2-worker-and-scaling.md`.
Deployed image: `sha-7257d93923df` (live:3, backfill:3), chaos hooks off.

| # | Criterion | Result | Key number | File |
|---|---|---|---|---|
| 01 | Code quality (ruff, mypy --strict, pytest) | PASS | 95.70 % coverage | 01-code-quality.txt |
| 02 | Image: arm64, non-root, libvips | PASS | uid 10001, libvips 8.18.8 | 02-image.txt |
| 03 | Smoke from 0 tasks | PASS | DONE in 201 s, 566 ms processing | 11-smoke.json |
| 04 | Metadata stripped | PASS | had_gps=true → no EXIF in output | 11-smoke.json |
| 05 | Duplicate delivery is idempotent | PASS | Outcome=Duplicate metric 1.0 | 12b-duplicate.json, 05-duplicate-metric.txt |
| 06 | Bad inputs rejected, not retried | PASS | CORRUPT / TOO_MANY_PIXELS / UNSUPPORTED_FORMAT, attempts 1 | 12a-bad-inputs.json |
| 07 | Poison message → DLQ → alarm → email → redrive | PASS | 3 receives, alarm 22:28:56 IST, email received, DONE on attempt 4 | 12c-dlq.json, 12c-dlq-timeline.txt, 12c-redrive-move-task.json |
| 08 | Graceful drain on stop | PASS | 2 completed, 1 released, 0 abandoned in 0.4 s; 200/200 DONE | 12d-drain.json |
| 09 | Scaling under load (1,000 images) | PASS | 1000/1000 in 289 s, peak 10 tasks, back to 0 357 s after empty | 13-scaling.json, 13-scaling-log.txt, 13-graphs/ |
| 10 | Terraform does not fight CI/autoscaling | PASS | plan clean with live:3 running | 10-plan-after-deploy.txt |
| 11 | Least privilege | PASS | Access Analyzer: 0 findings | 11-least-privilege.txt |
| 12 | Idle cost | PASS | 0/0 tasks, all queues + DLQs empty | 00-verify.txt |
| 13 | Config from Parameter Store, no rebuild | PASS | 20 secrets; concurrency 2→3 same digest | 13-task-definition-config.json, 10-config-without-rebuild.txt |
| 14 | Encrypted data works (KMS) | PASS | worker role kms:Decrypt via S3 and DynamoDB in CloudTrail | 14-kms-decrypt-cloudtrail.json |
| 15 | Multi-AZ placement | PASS | ap-south-1a + ap-south-1b; 7 Spot, 3 On-Demand | 13-scaling.json |
| 16 | Auto-healing | PASS | hung task UNHEALTHY → replaced; image DONE on attempt 2 | 12e-auto-healing.json |
| 17 | Rolling deployment | PASS | 100/200, circuit breaker + rollback | 17-rolling-service-events.txt, 17-deployment-configuration.json |

Finding: scale-from-zero latency (~3.5 min) is dominated by the SQS → CloudWatch metric delay, not by processing (~0.6 s) or task start (~40 s).
