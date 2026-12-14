# PROGRESS

Single source of truth for where the build is. The agent updates this file at the end of every task and every session. One line of evidence per ticked task (command + key result, or a path under `docs/evidence/`). Rubric criteria (C1–C9, see `docs/00-project-overview.md`) are noted per task so coverage is visible.

## Last session
- Date: 2026-12-14
- Done: Phases 3 and 4 built and applied on dev (pipelines, upload API canary, GuardDuty gate, backfill, realtime, loadgen, web UI). Trimmed proof (ADR-037): E2 burst 1,220/1,220 DONE, 0 -> 8 -> 10 -> 0 tasks, $0.0075 per 1,000; E5 every undecodable file REJECTED with its reason code; E7 alarm rollback 1,166/1,166; E9 EICAR rejected and unreadable, 469/469 clean DONE. Zero lost in every run. Project report PDF `docs/Thumbflow-Project-Report.pdf`. UI served publicly from one Fargate task (ADR-038), `make web-url`; an upload from it reached DONE.
- Teardown: dev destroyed 2026-12-14 (paused workers, malware gate off, then 233 resources destroyed; nothing tagged left but the bootstrap state bucket; KMS key PendingDeletion until 2026-12-21). Evidence `docs/evidence/final-cleanup/`.
- Next: bootstrap destroy (state bucket has prevent_destroy; CI roles), then the billing check after 24 h.
- Open risks / questions for the human: (1) CloudFront needs AWS account verification (Support case, account owner). (2) Lambda concurrency quota is 10, which limits upload bursts (quota increase, account owner). (3) The malware gate stayed on: the gate-off apply was not approved. (4) 6 messages from the pre-activation EICAR uploads sit in the live DLQ. (5) AWS access is an IAM user key, not SSO; the OIDC provider belongs to another project (ADR-030).

## Human inputs needed
- [x] AWS account ID for `expected_account_id` — 251929332238 (in git-ignored tfvars)
- [x] AWS CLI profile name and region — `default` (IAM user, see risks), `ap-south-1`
- [x] GitHub repository `OWNER/REPO` + `gh auth login` — `something1703/thumbflow` (public)
- [x] Alert email stored as SecureString (`/uc15/dev/secure/alert-email`) — and confirm the SNS email — confirmed 2026-12-13
- [x] Monthly budget in USD (default 25) — default kept
- [x] Approval for bootstrap apply (1.3) — "run everything", 2026-12-13
- [ ] Approval + date for the staging parity run (3.9)
- [ ] Demo-week dates for `private_networking = true` (4.8 / 5E)
- [ ] Pricing Calculator estimate, cost allocation tags, Well-Architected Tool review (5E)
- [ ] Team members and roles for the contribution table (if not solo)

## Rubric coverage tracker
| Criterion | Max | Key evidence | Status |
|---|---|---|---|
| C1 Architecture | 8 | diagram (AZs/subnets), `07-well-architected.md`, WA Tool report | ☐ |
| C2 Implementation | 12 | phase 2 + 4 gates, private networking, live demo | ☐ |
| C3 IaC | 10 | `infra/`, dev + staging parity, github script, teardown/rebuild | ☐ |
| C4 CI/CD | 10 | pipelines, rolling + canary, E7 + E7b | ☐ |
| C5 Security | 8 | KMS, Parameter Store, OIDC, scans, private subnets, `security.md` | ☐ |
| C6 Monitoring | 7 | dashboard, alarms + email, auto-healing, live recovery | ☐ |
| C7 Cost | 3 | Pricing Calculator, tags, final clean-up evidence | ☐ |
| C8 Docs & Git | 5 | README, CONTRIBUTING, branch/PR history, tags | ☐ |
| C9 Demo & viva | 7 | presentation, question bank, contributions | ☐ |

---

## Phase 1 — Foundation · gate: ☑ 2026-12-13 · tag `v0.1.0`
- [x] 1.1 Repo scaffold, tooling, first commit (C8) — `a405a2e`; pre-commit installed; trunk commits per ADR-029
- [x] 1.2 Preflight and region check — `make preflight` passes; Fargate/Spot ACTIVE, ARM64, GuardDuty S3, Batch Ops, FIS stop-task available; quota 8 vCPU vs need 7 → `docs/evidence/phase-1/02a-region-check.txt`, `02b-preflight.txt`
- [x] 1.3 Bootstrap stack — human-approved apply (C3, C5) — 16 added; state bucket `uc15-tfstate-<acct>`, roles uc15-gha-{plan,deploy,apply}; existing OIDC provider reused (ADR-030) → `docs/evidence/phase-1/bootstrap-outputs.json`, `14-ci-identity.txt`
- [x] 1.4 `infra/stack` + `envs/dev` + `envs/staging` (validate/plan only) (C3) — dev applied (91 added), no drift; staging validates + plans, not applied → `docs/evidence/phase-1/01-no-drift.txt`, `20-staging-plan.txt`
- [x] 1.5 Network: 2 AZs, public + private subnets, gateway endpoints, flow logs (C2) — 2+2 subnets in 1a/1b, flow logs ACTIVE (REJECT) → `docs/evidence/phase-1/19-network.txt`
- [x] 1.5a Security module: KMS key, Parameter Store, SecureString email (C5) — CMK rotation on; 21 worker params; email SecureString on `alias/uc15-dev-data` → `docs/evidence/phase-1/16-kms.txt`, `17-parameter-store.txt`
- [x] 1.6 Storage (originals SSE-KMS + Bucket Key) — BPA ×4, TLS deny, versioning, Bucket Key → `docs/evidence/phase-1/10-bucket-hardening.txt`
- [x] 1.7 Messaging + S3 → SQS notification — test event seen + deleted; 4 d / 14 d / maxReceiveCount 3; SourceArn+SourceAccount → `docs/evidence/phase-1/04-s3-test-event.json`, `09-retention.txt`, `11-queue-policy.json`
- [x] 1.8 Metadata table (CMK) — on-demand, stream, `by_run`, TTL, PITR, SSE KMS → `docs/evidence/phase-1/12-table-shape.txt`
- [x] 1.9 ECR repositories — `uc15-dev/worker`, `uc15-dev/loadgen` (immutable, scan on push) applied
- [x] 1.10 Observability baseline (SNS, budget, DLQ alarms) (C6, C7) — budget + 3 alarms applied, DLQ alarm fired OK→ALARM; SNS email confirmed → `docs/evidence/phase-1/13-cost-guard.txt`
- [x] 1.11 Terraform tests — `make test-tf`: messaging 5/5, storage 5/5 (mock provider; mutations caught)
- [x] 1.12 `make status` v1 — 4 queues + 3 alarms against real AWS → `docs/evidence/phase-1/15-make-status.txt`
- [x] 1.13 Event path verified on AWS — `tools/verify_phase1.sh`: 1 record/upload with key+size+versionId, prefix filter, `a+b%2Bc.jpg` decodes, DLQ after 3 receives + alarm → `docs/evidence/phase-1/05`–`08`
- [x] 1.14 Architecture diagram v0 (C1) — `docs/architecture.svg`
- [x] Gate: `/verify-phase 1` all PASS (21/21) → `docs/evidence/phase-1/SUMMARY.md`

## Phase 2 — Worker and autoscaling · gate: ☑ 2026-12-13 · tag `v0.2.0`
- [x] 2.1 Config, logging, metrics, ids — c24f98c; pydantic-settings validators, JSON logs, EMF (unknown names raise), UUIDv7/v5 ids
- [x] 2.2 Message parsing — c24f98c; shapes A–D + TestEvent, hypothesis fuzz: `parse()` never raises
- [x] 2.3 Ledger — 781caef; conditional claim race: 25 rounds on DynamoDB Local, exactly one winner
- [x] 2.4 Engines (vips, pillow) — 43d1d3d; libvips 8.18.8 block_untrusted, header-only probe, EXIF/GPS stripped
- [x] 2.5 Storage I/O — 43d1d3d; exact VersionId download, streaming size cap
- [x] 2.6 Runner (heartbeat, protection, drain, health) — 5628e68, 33886be (drain grace counted from SIGTERM); `make test-py` 95.66 % coverage
- [x] 2.7 Container — 5338639, 8c35ec2 (/tmp VOLUME for UID 10001 on Fargate); arm64, 85 MB compressed, read-only root
- [x] 2.8 Cluster — 81fc50e; `uc15-dev`, Container Insights, FARGATE + FARGATE_SPOT
- [x] 2.9 worker_service module (Parameter Store secrets, rolling, step scaling) (C2, C4, C5) — 81fc50e; `terraform test` 6/6 incl. step boundaries (mutation-checked); ECS Exec off (ADR-031)
- [x] 2.10 First deploy + `make deploy` + config-without-rebuild demo — cea0936, b8829d0; `make plan` clean after deploy; docs/evidence/phase-2/10-config-without-rebuild.txt (concurrency 2→3, same digest)
- [x] 2.11 `make smoke` v1 — PASS from 0 tasks in 201 s (566 ms processing), arm64/Spot, no GPS; docs/evidence/phase-2/11-smoke.json
- [x] 2.12 Failure paths on AWS (duplicate, rejects, DLQ, drain, auto-healing) (C6) — 12a–12e evidence; DLQ alarm email received; drain 0 abandoned; hung task replaced by ECS
- [x] 2.13 First scaling run (1,000 images, both AZs) — 560af88; 1000/1000 in 289 s, peak 10 tasks in 2 AZs, back to 0 in 357 s; docs/evidence/phase-2/13-graphs/
- [x] 2.14 `make status` v2 — 27b2d90; desired/running/pending, rollout, bounds, mode, last scaling activity
- [x] Gate: `/verify-phase 2` — 17/17 PASS, docs/evidence/phase-2/SUMMARY.md

## Phase 3 — CI/CD and observability · gate: ☐ · tag `v0.3.0`
- [x] 3.1 `tools/github_setup.sh` (variables, environments, branch protection) (C3, C8) — `make github`; 6 variables, 0 secrets, dev + staging with reviewer, `main` requires `ci-ok`; docs/evidence/phase-3/11-github-setup.txt
- [x] 3.2 `ci.yml` (tests, scans, gitleaks, plans for dev + staging) (C4, C5) — PR #1: plan comments for dev + staging; failing ruff commit blocked the merge (02-*.txt)
- [x] 3.3 `infra.yml` (per-environment apply with approval) — plan (read-only role, plan file in the state bucket) → environment approval → saved plan applied; OIDC immutable subjects (ADR-033)
- [x] 3.4 `deploy-worker.yml` (rolling) (C4) — run 49146012490: merge → live:5/backfill:5 → smoke PASS in 15.5 min; build.json on the site bucket (04-*.json)
- [x] 3.5 Deploy safety (circuit breaker + alarm rollback) — `alarms {}` on both services watching `worker-error-rate`; `terraform test` 7/7
- [x] 3.6 Dashboard, alarms, saved queries, auto-healing alert (C6) — `uc15-dev-pipeline` (14 widgets), slo-latency, 5 saved queries, task-replaced EventBridge rule; module tests 3/3
- [x] 3.7 Smoke test hardening — JSON on every path, exit 0/1/3 (PASS/FAIL/TIMEOUT), ledger checks unit-tested, names from Parameter Store in CI
- [ ] 3.8 Rolling rollback rehearsal —
- [ ] 3.9 Staging parity run: apply, smoke, destroy — human-approved (C3) —
- [~] 3.10 Docs + diagram updated — runbook (setup script, workflows, rehearsal, redeploy), README delivery section, ADR-032/033; diagram pending
- [ ] Gate: `/verify-phase 3`

## Phase 4 — Hardening and delivery · gate: ☐ · tag `v0.4.0`
- [ ] 4.1 Upload API + canary via CodeDeploy + `deploy-lambdas.yml` (C4) —
- [ ] 4.2 CloudFront delivery + `make smoke` v2 —
- [ ] 4.3 Malware gate (on and off verified) (C5) —
- [ ] 4.4 Backfill lane —
- [ ] 4.5 `backlog_per_task` mode —
- [ ] 4.6 FIS template dry run (C6) —
- [ ] 4.7 Security review + TLS checks + `docs/security.md` (C5) —
- [ ] 4.8 Private networking mode, both ways, cost measured (C2, C5) —
- [ ] 4.9 Canary rollback rehearsal (C4) —
- [ ] Gate: `/verify-phase 4`

## Phase 5 — Proof and presentation · gate: ☐ · tag `v0.5.0` → `v1.0.0` after evaluation
- [ ] 5A Tooling: corpus, loadgen (+remote), recorder, reconcile, report —
- [ ] 5B Realtime layer + 60-client check —
- [ ] 5C Web UI (5 screens) + `web.yml` —
- [ ] 5D E1 —
- [ ] 5D E2 —
- [ ] 5D E3 —
- [ ] 5D E4 —
- [ ] 5D E5 —
- [ ] 5D E6 —
- [ ] 5D E7 (rolling rollback) —
- [ ] 5D E7b (canary rollback) —
- [ ] 5D E8 —
- [ ] 5D E9 —
- [ ] 5E Final architecture diagram (C1) —
- [ ] 5E Well-Architected doc + WA Tool report (C1) —
- [ ] 5E Pricing Calculator + `08-cost.md` complete (C7) —
- [ ] 5E Final README (C8) —
- [ ] 5E Viva prep: question bank numbers, contribution table (C9) —
- [ ] 5E Presentation script incl. live recovery segment + dry run (C6, C9) —
- [ ] 5E Demo week: private networking on —
- [ ] 5E Backup video —
- [ ] 5E Teardown rehearsal —
- [ ] Gate: `/verify-phase 5`
- [ ] **After the evaluated demo:** final clean-up evidence (`08-cost.md` §6), bootstrap destroyed, tag `v1.0.0` (C7)

## Deviations log
(Every deviation from the docs, with the ADR number that records it.)
- 2026-12-13 — Commit directly to `main` instead of branch + PR per task (human request) → ADR-029; CONTRIBUTING.md and CLAUDE.md §5/§7 updated.
- 2026-12-13 — AWS provider 6.x deprecates GSI `hash_key`/`range_key`; `by_run` uses `key_schema` blocks (same index shape as architecture §6).
- 2026-12-13 — Env backends take the bucket from a git-ignored `backend.hcl` (from bootstrap output) so `backend.tf` holds no account-specific name.
- 2026-12-13 — The account already had a GitHub OIDC provider owned by another project (`Project=EdgeVault-demo`); bootstrap references it read-only via `existing_oidc_provider_arn` → ADR-030.
- 2026-12-13 — Project named **Thumbflow**; public repo https://github.com/something1703/thumbflow.
- 2026-12-13 — Budget notifications go through the CMK-encrypted SNS topic (key policy grants budgets/cloudwatch/events) — the Phase 1 pitfall's "SNS with a policy" option.
- 2026-12-13 — ECS Exec disabled on workers (read-only root wins; no `ssmmessages:*`) → ADR-031; architecture §3/§9 updated.
- 2026-12-13 — Fargate task volumes are root-owned unless the image declares the path as `VOLUME`; the worker Dockerfile now chowns and declares `/tmp` (first deploy crash-looped on `/tmp/heartbeat`).
- 2026-12-13 — Drain grace now counts from SIGTERM, and the worker exits instead of joining abandoned job threads (both found in the Phase 2 AWS runs; contracts §7 note updated).
- 2026-12-13 — AWS refuses a step policy with a fully open step; scale-in to 0 uses two covering steps `(-inf,1)` and `[1,inf)`, both ExactCapacity 0.
- 2026-12-13 — `WORKER_CONCURRENCY` is now a stack variable (`worker_concurrency`, default 2) so the config-without-rebuild demo goes through Terraform.
- 2026-12-13 — Finding (not a deviation): scale-from-zero takes ~3.5 min because CloudWatch SQS metrics arrive ~2–3 min late; worker processing itself is ~0.6 s. Input for Phase 4/5 scaling-mode comparison.
