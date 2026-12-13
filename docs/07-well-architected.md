# 07 — Well-Architected review

How every major design choice maps to the six pillars of the AWS Well-Architected Framework, with the evidence that backs it and the trade-offs we accepted. Rubric criterion 1 asks for exactly this. In Phase 5 the same answers are also entered into the **AWS Well-Architected Tool** (free) as a workload review, and its PDF report is saved to `docs/evidence/phase-5/`.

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
| Make frequent, small, reversible changes | Short-lived branches + PRs (ADR-028); rolling and canary deploys with automatic rollback (ADR-026) | Git history, E7/E7b |
| Refine procedures frequently | Runbook updated in the same commit as behaviour changes; every deviation recorded as an ADR | `06-runbook.md`, `03-decisions.md` |
| Anticipate failure | Failure paths designed and tested before the demo: poison input, crash → DLQ, worker kill, bad deploy | E5, E6, E7 |
| Learn from operational events | Each experiment report ends with "what we changed because of this" | `docs/experiments/` |
| Observability | Structured JSON logs with correlation IDs, EMF metrics, dashboard, alarms → SNS, saved Logs Insights queries | Phase 3 evidence |

## 2. Security

| Area | Controls | Evidence |
|---|---|---|
| Identity and access | IAM roles only; separate task/execution roles per lane; resource-scoped policies; `kms:ViaService` conditions; CI via GitHub OIDC with three narrowly scoped roles; IAM Access Analyzer policy validation | Phase 2/4 evidence, ADR-015 |
| Detection | CloudTrail (account default), VPC Flow Logs (rejects), GuardDuty Malware Protection for S3, alarms on DLQ/errors/task replacements | Phase 4 evidence, E9 |
| Infrastructure protection | Private subnets with no internet route and VPC endpoints (demo/staging), security groups with no inbound rules for workers, endpoint SG accepting 443 only from workers; API throttling | ADR-023, Phase 4 evidence |
| Data protection | KMS CMK (rotation on) for originals, ledger and SecureString parameters; SSE-S3/SSE-SQS elsewhere; TLS enforced by bucket policy, CloudFront minimum TLS 1.2, HTTPS/WSS-only APIs; EXIF/GPS stripped from outputs; originals never public | ADR-024, E1 GPS check |
| Application security | Presigned POST with size/type/key constraints; magic-byte allowlist; libvips untrusted loaders blocked; pixel limit before decode; malware gate with tag-based access control | `security.md`, E5, E9 |
| Supply chain | Pinned versions and lockfiles; Trivy, checkov, gitleaks, ECR scan on push; immutable image tags | CI runs |
| Incident response | Runbook troubleshooting table; DLQ redrive procedure; `make pause` emergency stop | `06-runbook.md` |

## 3. Reliability

| Design principle | How we apply it | Evidence |
|---|---|---|
| Automatically recover from failure | Container health checks → ECS replaces unhealthy tasks; circuit breaker + alarm rollback; SQS visibility timeout returns work from crashed tasks; DLQ after 3 attempts | E5, E6, E7 |
| Test recovery procedures | FIS stops half the workers mid-burst; graceful-stop test; DLQ redrive test; teardown + rebuild rehearsal | E6, Phase 5 evidence |
| Scale horizontally | Stateless workers scaled on queue depth, 0 → N → 0 | E2, E3 |
| Stop guessing capacity | Scaling policies driven by backlog; task size chosen from E4 data | E3, E4 |
| Manage change through automation | Pipelines only; no console changes | Phase 3 evidence |
| Idempotency | Ledger with conditional writes and leases; deterministic output keys | ADR-003, E5 duplicate replay |

**Availability and failure domains**: workers across two AZs; regional managed services (S3, SQS, DynamoDB, Lambda, API Gateway, EventBridge) replicate across AZs; no single-AZ component in the data path (`01-architecture.md` §20).

**Recovery objectives (single region, by design)**

| Scenario | RPO | RTO | Mechanism |
|---|---|---|---|
| Worker task / AZ loss | 0 (no committed work lost) | minutes (scaling + task start) | SQS redelivery, multi-AZ tasks |
| Bad worker deploy | 0 | minutes (automatic rollback) | Circuit breaker + alarm rollback |
| Bad API deploy | 0 | ≤ 5 min (canary window) | CodeDeploy alarm rollback |
| Accidental overwrite/delete of an original | 0 within 7 days | minutes | S3 versioning (noncurrent retention 7 days) |
| Ledger corruption | ≤ 5 min | < 1 h | DynamoDB PITR |
| Full stack loss (region intact) | originals/ledger per above | rebuild time measured in Phase 5 | Terraform from scratch |
| Region loss | out of scope | out of scope | Would need cross-region replication + a second stack; documented as a production follow-up |

## 4. Performance efficiency

| Choice | Why | Evidence |
|---|---|---|
| libvips with shrink-on-load and sequential access | Lower CPU and memory per image than full decode | E4 |
| Parallelism across images, 1 libvips thread each | Avoids CPU oversubscription on small tasks | E4 |
| Graviton (ARM64) Fargate | Better price/performance for this CPU-bound work | E4 cost per 1,000 |
| Long polling, batch receive (10) | Fewer empty receives, lower latency at low load | E1 |
| Queue-depth scaling, compared with backlog-per-task | Scale to the real backlog | E3 |
| CloudFront with immutable keys | Thumbnails served from edge caches; no origin load for repeat views | Phase 4 `x-cache: Hit` |
| WebP + JPEG outputs | Smaller bytes for modern clients with a universal fallback | E1 bytes in/out |

## 5. Cost optimisation

| Practice | Implementation | Evidence |
|---|---|---|
| Consumption model | Scale to zero; on-demand DynamoDB; pay-per-request APIs; no always-on load balancer or NAT | `make status` at rest |
| Measure efficiency | Cost per 1,000 thumbnails from task-seconds and published prices | E2–E4 summaries |
| Right-size | Task size chosen by E4; separate smaller limits in staging | E4, `01-architecture.md` §19 |
| Use cheaper capacity | Fargate Spot (with On-Demand weight for the live lane), Graviton | ADR-008 |
| Expenditure awareness | AWS Budgets with alerts; Pricing Calculator estimate; tagging on every resource | `08-cost.md` |
| Decommission | One-command teardown with verification via the tagging API; staging destroyed after use | Teardown evidence |

## 6. Sustainability

| Practice | Implementation |
|---|---|
| Match supply to demand | Scale to zero; nothing runs idle |
| Use efficient hardware | Graviton |
| Use efficient software | libvips streaming; small WebP outputs reduce bytes stored and transferred |
| Reduce data kept | Lifecycle on noncurrent versions (7 days), Intelligent-Tiering for originals after 30 days, 14-day log retention |
| Avoid unnecessary infrastructure | Private networking only when needed; staging only while proving parity |

## Known trade-offs and risks (stated openly in the viva)

| Trade-off | Why we accept it | What production would add |
|---|---|---|
| Single region | No cross-region requirement in the brief; cost | S3 cross-region replication, DynamoDB global table, second stack |
| Public-subnet mode while idle | ~0 idle cost; no inbound rules | Always-private with endpoints or a shared egress VPC |
| Scaling metric lag (1-min SQS metrics) | Native, no extra components | Custom high-resolution backlog metric or event-driven scaler |
| Fargate Spot interruptions | Idempotent workers make it safe; On-Demand weight guarantees progress | Capacity reservations not needed for this workload |
| No customer domain/TLS certificate | Default CloudFront certificate is valid TLS | ACM certificate + Route 53 alias |
