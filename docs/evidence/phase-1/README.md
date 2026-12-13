# Phase 1 evidence — 2026-12-13, account 251929332238, ap-south-1

Produced by `tools/verify_phase1.sh` (criterion numbers follow `docs/phases/phase-1-foundation.md`).

| # | Criterion | Result | File |
|---|---|---|---|
| 01 | No drift after apply | PASS | 01-no-drift.txt |
| 02 | fmt / validate / tflint / checkov / tests | PASS | 02-static-checks.txt, 02a-region-check.txt, 02b-preflight.txt |
| 03 | Account lock refuses another account | PASS | 03-account-lock.txt |
| 04 | `s3:TestEvent` seen and deleted | PASS | 04-s3-test-event.json |
| 05 | One well-formed event per upload (key, size, versionId) | PASS | 05-upload-event.json |
| 06 | Prefix filter (`other/` produces nothing) | PASS | 06-prefix-filter.txt |
| 07 | URL-encoded keys decode with `unquote_plus` | PASS | 07-url-encoding.txt |
| 08 | DLQ after 3 receives; DLQ alarm OK → ALARM | PASS | 08-dlq-and-alarm.txt |
| 09 | Retention 4 d < DLQ 14 d, maxReceiveCount 3 | PASS | 09-retention.txt |
| 10 | BPA, encryption, TLS-only, versioning | PASS | 10-bucket-hardening.txt |
| 11 | Queue policy: SourceArn + SourceAccount | PASS | 11-queue-policy.json |
| 12 | Table: on-demand, stream, by_run, TTL, PITR | PASS | 12-table-shape.txt |
| 13 | Budget + confirmed SNS email | **PENDING** — subscription awaiting human confirmation | 13-cost-guard.txt |
| 14 | OIDC provider + exact `sub` per CI role | PASS | 14-ci-identity.txt, bootstrap-outputs.json |
| 15 | `make status` against real AWS | PASS | 15-make-status.txt |
| 16 | CMK, rotation, originals + table on CMK | PASS | 16-kms.txt |
| 17 | Parameter Store (21 params, SecureString on CMK) | PASS | 17-parameter-store.txt |
| 18 | No secrets (gitleaks), hook installed | PASS | 18-gitleaks.txt |
| 19 | 2 AZs, public + private, flow logs | PASS | 19-network.txt |
| 20 | Staging validates and plans, not applied | PASS | 20-staging-plan.txt |
| 21 | Git history | saved | 21-git-history.txt |

Throwaway objects from the checks were deleted (all versions); queues were left empty.
