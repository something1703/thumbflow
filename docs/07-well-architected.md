# 07 — Well-Architected review

How every major design choice maps to the six pillars of the AWS Well-Architected Framework, with the evidence that backs it and the trade-offs we accepted. Rubric criterion 1 asks for exactly this. In Phase 5 the same answers are also entered into the **AWS Well-Architected Tool** (free) as a workload review, and its PDF report is saved to `docs/evidence/phase-5/`.

Status of this document: updated against the code in `infra/` (stack, modules, bootstrap) and the evidence in `docs/evidence/phase-1` to `phase-4`. Cells that need numbers from the Phase 5 experiments contain an HTML comment marker such as `<!-- E2 result -->` and are filled by `docs/experiments/E<N>-<slug>.md`; nothing measured is quoted before it exists. The control-by-control security view is in `security.md`.

The diagram for this review is `architecture-v2.svg` (both Availability Zones, public and private subnets, endpoints, security groups, data flow, scaling loop, canary and rolling deploy paths, flag-gated components dashed).

## Summary

| Pillar | Our one-line answer |
|---|---|
| Operational excellence | Everything is code (Terraform, pipelines, even GitHub settings); every change is reviewed, tested, deployed automatically and observable. |
| Security | Least-privilege roles, no long-lived credentials, KMS + TLS, private networking, untrusted-input controls, malware gate, scanning in CI. |
| Reliability | Queue-based decoupling, idempotent processing, DLQ, multi-AZ, graceful drain, automatic rollback, proven by chaos tests with zero lost images. |
| Performance efficiency | libvips streaming engine, right-sized Graviton tasks chosen by measurement, scaling on queue depth, CDN delivery with immutable caching. |
| Cost optimisation | Scale to zero, Fargate Spot, Graviton, no NAT gateway, budget alarm, cost per 1,000 thumbnails measured, one-command teardown. |
| Sustainability | Nothing runs when idle, ARM (Graviton) compute, efficient image engine, small outputs (WebP), short log retention, lifecycle rules on storage. |

## 1. Operational excellence

| Design principle | How we apply it | Evidence |
|---|---|---|
| Perform operations as code | Terraform for all infrastructure; `tools/github_setup.sh` for repository settings; Make targets for every routine operation | `infra/`, `Makefile`, Phase 1/3 evidence |
| Make frequent, small, reversible changes | Trunk-based development with small Conventional Commits to `main`, gated by pre-commit hooks and CI (ADR-029, ADR-032); rolling worker deploys and canary API deploys with automatic rollback (ADR-026) | Git history, E7/E7b |
| Refine procedures frequently | Runbook updated in the same commit as behaviour changes; every deviation recorded as an ADR | `06-runbook.md`, `03-decisions.md` |
| Anticipate failure | Failure paths designed and tested before the demo: poison input, crash → DLQ, worker kill, bad deploy | E5, E6, E7 |
| Learn from operational events | Each experiment report ends with "what we changed because of this". Already happened twice: the rollback rehearsal showed scale-in firing under a steady trickle (ADR-034); the Phase 2 runs showed SQS metric lag dominating scale-from-zero time | `docs/experiments/`, ADR-034, `PROGRESS.md` deviations log |
| Observability | Structured JSON logs with correlation IDs, EMF metrics (`UC15/Pipeline`), dashboard `uc15-<env>-pipeline`, alarms → SNS, saved Logs Insights queries, an EventBridge `task-replaced` notification so auto-healing is visible, API Gateway access logs, X-Ray on Lambdas | Phase 3 evidence, `modules/observability` |
| Deployment strategy matched to workload | Workers: rolling (`100 % / 200 %`, circuit breaker, error-rate alarm rollback). Upload API: canary through a Lambda alias and CodeDeploy `LambdaCanary10Percent5Minutes` with alarm rollback. Terraform applies: saved plan, human approval in a GitHub environment, apply of exactly that plan | ADR-026, ADR-033, `.github/workflows/`, E7 and E7b: <!-- E7 and E7b results --> |

## 2. Security

| Area | Controls | Evidence |
|---|---|---|
| Identity and access | IAM roles only (no users or access keys for the project); separate task and execution roles per lane; one role per Lambda; resource-scoped policies; `kms:ViaService` conditions; CI via GitHub OIDC with three narrowly scoped roles pinned to an exact `sub`; IAM Access Analyzer policy validation (4.7, <!-- 4.7 Access Analyzer output -->) | `security.md` §2, Phase 2 evidence, ADR-015 |
| Detection | CloudTrail (account default), VPC Flow Logs (rejects), GuardDuty Malware Protection for S3 (flag `malware_gate`), alarms on DLQ, errors, API 5xx and task replacements, post-scan-failure alert | `docs/evidence/phase-4/gate-eicar.txt`, E9 |
| Infrastructure protection | Private subnets with no internet route and VPC endpoints (demo week and staging), security groups with no inbound rules for workers, endpoint SG accepting 443 only from workers; no NAT gateway; HTTP API stage throttling 25 rps, burst 50; WebSocket stage throttling | ADR-023, `docs/evidence/phase-1/19-network.txt`; private-mode evidence <!-- 4.8 private networking evidence --> |
| Data protection | KMS CMK (rotation on) for originals, both DynamoDB tables, SecureString parameters, logs and alerts; SSE-S3/SSE-SQS elsewhere; TLS enforced on every bucket by policy, HTTPS/WSS-only APIs, CloudFront redirect to HTTPS and HSTS (the default certificate fixes the viewer TLS floor at `TLSv1`, ADR-035); EXIF/GPS stripped from outputs; originals never public | ADR-024, `docs/evidence/phase-1/10-bucket-hardening.txt`, E1 GPS check |
| Application security | Presigned POST with exact key, size range, exact type and 300 s expiry; magic-byte allowlist; libvips untrusted loaders blocked; pixel limit before decode; non-root read-only containers; malware gate with tag-based read deny | `security.md` §5–6, `docs/evidence/phase-2/12a-bad-inputs.json`, E5, E9 |
| Supply chain | Pinned versions and lockfiles; Trivy, checkov, gitleaks, ECR scan on push; immutable image tags; every checkov suppression inline with a reason | CI runs, `security.md` §7 |
| Incident response | Runbook troubleshooting table; DLQ redrive procedure (`make redrive`); `make pause` emergency stop; alarm and `task-replaced` emails | `06-runbook.md` |

## 3. Reliability

| Design principle | How we apply it | Evidence |
|---|---|---|
| Automatically recover from failure | Container health checks → ECS replaces unhealthy tasks; circuit breaker + alarm rollback; SQS visibility timeout returns work from crashed tasks; DLQ after 3 attempts; CodeDeploy canary rollback for the API | E5, E6, E7, E7b |
| Test recovery procedures | FIS stops half the workers mid-burst; graceful-stop test; DLQ redrive test; hung-task replacement; teardown + rebuild rehearsal | `docs/evidence/phase-2/12c-*`, `12d-drain.json`, `12e-auto-healing.json`; E6: <!-- E6 result -->, teardown <!-- teardown rehearsal evidence --> |
| Scale horizontally | Stateless workers scaled on queue depth, 0 → N → 0. First scaling run (Phase 2): 1,000 images drained in 289 s, peak 10 tasks across both AZs, back to 0 tasks afterwards | `docs/evidence/phase-2/13-scaling.json`; E2: <!-- E2 result -->, E3: <!-- E3 result --> |
| Stop guessing capacity | Scaling policies driven by backlog; task size chosen from E4 data | E3, E4 |
| Manage change through automation | Pipelines only; no console changes | Phase 3 evidence |
| Idempotency | Ledger with conditional writes and leases; deterministic output keys | ADR-003, `docs/evidence/phase-2/12b-duplicate.json`, E5 duplicate replay |
| Isolate workloads | Live and backfill lanes have separate queues, DLQs, services and scaling; the realtime layer is a read-only consumer of the ledger stream and cannot slow the pipeline | ADR-013, E8: <!-- E8 result --> |

**Availability and failure domains**: workers across two AZs; regional managed services (S3, SQS, DynamoDB, Lambda, API Gateway, EventBridge) replicate across AZs; no single-AZ component in the data path (`01-architecture.md` §20).

**Recovery objectives (single region, by design)**

| Scenario | RPO | RTO | Mechanism |
|---|---|---|---|
| Worker task / AZ loss | 0 (no committed work lost) | minutes (scaling + task start) | SQS redelivery, multi-AZ tasks |
| Bad worker deploy | 0 | minutes (automatic rollback) | Circuit breaker + alarm rollback |
| Bad API deploy | 0 | ≤ 5 min (canary window) | CodeDeploy alarm rollback |
| Accidental overwrite/delete of an original | 0 within 7 days | minutes | S3 versioning (noncurrent retention 7 days) |
| Ledger corruption | ≤ 5 min | < 1 h | DynamoDB PITR |
| Full stack loss (region intact) | originals/ledger per above | rebuild time measured in Phase 5: <!-- rebuild time --> | Terraform from scratch (`make bootstrap`, `make init up`) |
| Region loss | out of scope | out of scope | Would need cross-region replication + a second stack; documented as a production follow-up |
| Malware gate scan result delayed or lost | 0 (object stays unreadable, upload is not processed) | scan time plus the EventBridge retry window (24 h, 185 attempts) | EventBridge target retry policy; post-scan-failure alert; tag-based deny fails closed |

## 4. Performance efficiency

| Choice | Why | Evidence |
|---|---|---|
| libvips with shrink-on-load and sequential access | Lower CPU and memory per image than full decode | E4: <!-- E4 result --> |
| Parallelism across images, 1 libvips thread each | Avoids CPU oversubscription on small tasks | E4 |
| Graviton (ARM64) Fargate | Better price/performance for this CPU-bound work | E4 cost per 1,000 |
| Long polling, batch receive (10) | Fewer empty receives, lower latency at low load | E1 |
| Queue-depth scaling, compared with backlog-per-task | Scale to the real backlog. Measured limit already seen: SQS metrics reach CloudWatch about 2–3 minutes late, so scale-from-zero takes about 3.5 minutes while processing one image takes well under a second (`PROGRESS.md` finding) | E2: <!-- E2 result -->, E3: <!-- E3 result --> |
| CloudFront with immutable keys | Thumbnails served from edge caches; no origin load for repeat views. The distribution is behind `cdn_distribution` while AWS verifies the account (ADR-035), so cache-hit evidence is pending | `x-cache: Hit` evidence: <!-- CDN cache evidence --> |
| Cached stats endpoint and stream-driven push | `GET /v1/stats` is cacheable for 2 s so many viewers cost about one origin call per edge; per-image progress is pushed from the DynamoDB stream instead of polled | ADR-016, 60-client check <!-- 5B 60-client evidence --> |
| Right-sized, measured task size | 0.5 vCPU / 1 GiB default until E4 picks the cheapest size that meets the SLO | E4: <!-- E4 result --> |
| WebP + JPEG outputs | Smaller bytes for modern clients with a universal fallback | E1 bytes in/out |

## 5. Cost optimisation

| Practice | Implementation | Evidence |
|---|---|---|
| Consumption model | Scale to zero; on-demand DynamoDB; pay-per-request APIs; no always-on load balancer or NAT | `make status` at rest |
| Measure efficiency | Cost per 1,000 thumbnails from task-seconds and published prices (Fargate ARM, ap-south-1: US$0.02383 per vCPU-hour, US$0.00261 per GB-hour; Spot discount assumed 70 %) | E2–E4 summaries, `08-cost.md` |
| Right-size | Task size chosen by E4; separate smaller limits in staging (`max_tasks` 4 / 2 against 10 / 4 in dev); the quota check in preflight (8 vCPU) sizes the dev maximum | E4, `01-architecture.md` §19, `docs/evidence/phase-1/02a-region-check.txt` |
| Use cheaper capacity | Fargate Spot (with On-Demand weight for the live lane), Graviton | ADR-008 |
| Expenditure awareness | AWS Budgets with alerts; Pricing Calculator estimate; tagging on every resource | `08-cost.md` |
| Decommission | Teardown by `terraform destroy` per environment (a `make destroy` wrapper is planned) with verification via the tagging API; staging destroyed after use; budget `uc15-<env>-monthly` as the tripwire | `08-cost.md` §6 teardown evidence: <!-- final cleanup evidence --> |

## 6. Sustainability

| Practice | Implementation |
|---|---|
| Match supply to demand | Scale to zero; nothing runs idle |
| Use efficient hardware | Graviton |
| Use efficient software | libvips streaming; small WebP outputs reduce bytes stored and transferred |
| Reduce data kept | Lifecycle on noncurrent versions (7 days), Intelligent-Tiering for originals after 30 days, 14-day log retention |
| Avoid unnecessary infrastructure | Private networking only when needed; staging only while proving parity; CloudFront, malware gate and FIS behind flags |

## Known trade-offs and risks (stated openly in the viva)

| Trade-off | Why we accept it | What production would add |
|---|---|---|
| Single region | No cross-region requirement in the brief; cost | S3 cross-region replication, DynamoDB global table, second stack |
| Public-subnet mode while idle | ~0 idle cost; no inbound rules | Always-private with endpoints or a shared egress VPC |
| Scaling metric lag (1-min SQS metrics) | Native, no extra components | Custom high-resolution backlog metric or event-driven scaler |
| Fargate Spot interruptions | Idempotent workers make it safe; On-Demand weight guarantees progress | Capacity reservations not needed for this workload |
| No customer domain/TLS certificate | Default CloudFront certificate is valid TLS but fixes the viewer policy at `TLSv1` (ADR-035) | ACM certificate, Route 53 alias, `TLSv1.2_2021` |
| CloudFront not yet created in this account | AWS account verification pending (ADR-035); the flag keeps every other Phase 4 component unblocked | Flip `cdn_distribution` after verification |
| WebSocket stage access logs off | Needs the account-wide API Gateway CloudWatch role shared with other workloads (ADR-036) | Enable `stage_access_logs` with the owner's approval |
| Unauthenticated public API | The brief has no user accounts; limits are enforced by S3 and throttling, not identity | WAF, per-client quotas, identity |
| Shared AWS account and shared OIDC provider | The account hosts other projects; our roles pin `sub`, our tags are `Project=uc15` (ADR-030) | Dedicated account |
| Local access through an IAM user key | No SSO in this account yet (`security.md` §8) | IAM Identity Center |

## AWS Well-Architected Tool review (human task, Phase 5)

1. Create a workload named "UC15 Thumbflow" in region `ap-south-1`, environment Production-like (pre-production), and answer the six pillars from the tables above.
2. Record the number of high and medium risk items and what is accepted in the trade-offs table.
3. Export the report PDF to `docs/evidence/phase-5/well-architected-report.pdf` and link it here: <!-- WA Tool report link -->
