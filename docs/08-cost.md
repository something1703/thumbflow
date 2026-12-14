# 08 — Cost estimate and resource hygiene

Rubric criterion 7 asks for an **AWS Pricing Calculator estimate**, right-sized/Free Tier resources, tagging, and **evidence of clean-up after the demo**. This file holds all four. Numbers marked *(fill)* are filled from the Pricing Calculator and from recorded runs — never guessed. Places that wait for a specific experiment carry an HTML comment marker such as `<!-- E2 result -->`; the same marker appears in `07-well-architected.md`.

Status: the structure below matches what `infra/` creates today (stack, modules, bootstrap). Unit prices in §1a are the published AWS prices for ap-south-1 that the repository already uses (`infra/stack/edge.tf`, `fargate_pricing`, read 2026-12-14). They drive the cost estimate in the recorder and the Web UI; the authoritative estimate is still the Pricing Calculator export.

## 1. Scenario we estimate (one project month)

| Assumption | Value | Source |
|---|---|---|
| Region | ap-south-1 | ADR-022 |
| Images processed | 25,000 (experiments) + 1,000 (demo) | `05-experiments.md` |
| Average original size | 3 MB | corpus manifest |
| Average processing time per image | *(fill from E1)* s on 0.5 vCPU / 1 GB <!-- E1 result --> | E1 |
| Worker task-hours | *(fill from recorded runs: sum of task-seconds ÷ 3600)* <!-- E2 result --> | recorder `summary.json` |
| Spot share of task-hours | *(fill)* % <!-- E2 result --> | recorder |
| Private networking on | 5 days (demo week) in dev + 1 day staging; 6 interface endpoints × 2 AZs = 12 endpoint-AZ units while on | ADR-023, `infra/modules/network` |
| Staging lifetime | 1 day | ADR-027 |
| CloudFront egress | < 5 GB | thumbnails are small |
| Log ingestion | *(fill from CloudWatch → Logs → usage)* GB | |
| GuardDuty scanned data | < 5 GB (only while `malware_gate = true`) | E9 |
| CloudFront | Not created while `cdn_distribution = false` (ADR-035); the estimate includes it as if enabled, actual spend until verification is 0 | ADR-035 |
| Realtime layer | 5 Lambdas, one WebSocket API, one connections table, DynamoDB stream reads; demo-sized traffic | `infra/modules/realtime` |

### 1a. Unit prices and derived task-hour cost

| Item | Value | Source |
|---|---|---|
| Fargate ARM64 vCPU, ap-south-1 | US$0.02383 per vCPU-hour | AWS Pricing API, `AmazonECS` `APS3-Fargate-ARM-*`, read 2026-12-14 |
| Fargate ARM64 memory, ap-south-1 | US$0.00261 per GB-hour | same |
| Fargate Spot discount | 0.7 assumed (Spot price = 30 % of On-Demand); the real discount varies and is only an assumption | `fargate_pricing.spot_discount_assumed` in `infra/stack/edge.tf` |
| Worker task (0.5 vCPU, 1 GB), On-Demand | 0.5 × 0.02383 + 1 × 0.00261 = **US$0.014525 per task-hour** | derived |
| Worker task, Spot (assumed) | 0.014525 × (1 − 0.7) = **US$0.0043575 per task-hour** | derived |
| Loadgen task (1 vCPU, 2 GB), On-Demand | 1 × 0.02383 + 2 × 0.00261 = US$0.02905 per task-hour, only while a remote load run is active | derived, `infra/modules/loadgen` |

Cost per 1,000 thumbnails = (task-seconds ÷ 3600 × hourly price of the capacity provider) ÷ (images ÷ 1000), summed over On-Demand and Spot task-seconds. `tools/recorder.py` computes this from the 2-second samples and prints it as an estimate; Cost Explorer is not used because its granularity is a day. The live lane runs `FARGATE_SPOT:3, FARGATE:1`, the backfill lane Spot only (ADR-008), so the blend depends on placement; E2 records the actual shares. Measured result: <!-- E2 cost per 1,000 -->

## 2. AWS Pricing Calculator (human task, Phase 5)

1. Open the AWS Pricing Calculator, create an estimate named **"UC15 thumbnail pipeline — project month"**, region **Asia Pacific (Mumbai)**.
2. Add one line per service below with the usage from §1. Use the "advanced" Fargate calculator with ARM64; add Spot and On-Demand as separate lines with their task-hour shares.
3. Group lines: *Compute*, *Storage & data*, *Messaging & APIs*, *Networking & delivery*, *Security*, *Observability*.
4. Save, copy the **public share link** into §3, and export the estimate (CSV/PDF) to `docs/evidence/phase-5/pricing-calculator.*`.

| Group | Service line | Usage driver | Monthly estimate |
|---|---|---|---|
| Compute | Fargate ARM64 Spot | task-hours × (0.5 vCPU, 1 GB) | *(fill)* |
| Compute | Fargate ARM64 On-Demand | task-hours × (0.5 vCPU, 1 GB) | *(fill)* |
| Compute | Lambda (upload API, five realtime functions, backfill enqueue), arm64, X-Ray on | requests, GB-seconds | *(fill — likely within free usage)* |
| Storage & data | S3 Standard (originals, thumbnails, runs, site) | GB-month + PUT/GET requests | *(fill)* |
| Storage & data | DynamoDB on-demand (images + connections tables, stream reads) | writes/reads, GB-month, PITR | *(fill)* |
| Storage & data | ECR | GB-month of images | *(fill)* |
| Messaging & APIs | SQS | requests (receives + sends + visibility changes) | *(fill)* |
| Messaging & APIs | API Gateway HTTP API + WebSocket API | requests, messages, connection-minutes | *(fill)* |
| Messaging & APIs | SNS (alerts topic, email) | notifications | *(fill — free tier)* |
| Messaging & APIs | EventBridge, S3 Batch Operations | rules (AWS service events), jobs + objects | *(fill)* |
| Networking & delivery | VPC interface endpoints (`ecr.api`, `ecr.dkr`, `logs`, `sqs`, `ssm`, `ecs`) | 6 endpoints × 2 AZs × hours + GB processed (demo week and staging only); S3 and DynamoDB gateway endpoints are free | *(fill)* |
| Networking & delivery | CloudFront (behind `cdn_distribution`, ADR-035) | GB out + requests | *(fill; US$0 until the account is verified)* |
| Security | KMS | 1 key-month + requests (reduced by S3 Bucket Key) | *(fill)* |
| Security | GuardDuty Malware Protection for S3 | GB scanned + objects tagged | *(fill — check free tier)* |
| Observability | CloudWatch | log ingestion/storage, custom metrics (EMF), Container Insights, alarms, dashboard | *(fill)* |
| Observability | AWS FIS (flag `chaos_hooks`) | action-minutes | *(fill)* |
| Observability | AWS Budgets, Parameter Store (standard parameters), X-Ray | budgets, parameters, traces | *(fill — likely within free usage)* |
| Delivery | CodeDeploy (Lambda deployments) | deployments | *(fill — no charge for Lambda deployments)* |
| | **Total** | | *(fill)* |

## 3. Results

- Pricing Calculator share link: *(fill)* <!-- Pricing Calculator link -->
- Estimated project-month total: *(fill)* <!-- Pricing Calculator total -->
- Measured cost per 1,000 thumbnails (from runs, ARM64 Spot/On-Demand mix): *(fill from E2/E4)* <!-- E2 and E4 cost per 1,000 -->
- Same workload estimated on x86 On-Demand: *(fill)* → saving *(fill)* %
- Idle cost per day with `private_networking = false`: *(fill — expected ≈ KMS key share + storage)*
- Idle cost per day with `private_networking = true`: *(fill — interface endpoints dominate; architecture §3 estimates US$3–4 per day for 12 endpoint-AZ units, i.e. 288 endpoint-hours per day times the Calculator's hourly rate)* <!-- 4.8 private networking cost measurement -->
- Actual spend for the project (Billing, filtered by tag `Project=uc15`): *(fill at the end)* <!-- final spend -->

Budget note: the monthly budget `uc15-<env>-monthly` (default US$25, alerts at 50/80/100 % actual and 100 % forecast, delivered through the KMS-encrypted alerts topic) currently counts the whole AWS account, which also hosts other projects, so its alerts are noise until it is filtered to `Project=uc15` (`PROGRESS.md` open risk). The cost allocation tag activation below is a prerequisite for that filter.

Note on Free Tier: AWS changed the Free Tier for accounts created from mid-2025 to a credit-based plan; check which plan your account is on (Billing → Free Tier) and record it here, because it changes how the estimate should be read.

## 4. Right-sizing and Free Tier choices

| Choice | Effect |
|---|---|
| Task size picked from E4 (smallest size meeting the SLO) | No over-provisioned vCPU/memory |
| Scale to zero, max tasks capped (live 10 / backfill 4 in dev; 4 / 2 in staging) | No idle compute; bounded worst case; fits the 8 vCPU Fargate quota found by preflight |
| Fargate Spot + Graviton | Lower price per vCPU-hour |
| No NAT gateway, no load balancer | Removes the two classic always-on costs |
| On-demand DynamoDB, HTTP API (not REST API), Lambda for the API | Pay per request at low volume |
| CloudFront in front of thumbnails | Cheaper egress tier and fewer S3 GETs |
| ECR basic scanning (free) instead of enhanced | Scanning without per-image charges |
| Log retention 14 days, lifecycle rules on S3 | Storage does not grow unbounded |
| Interface endpoints only in demo week/staging | Security posture when it matters, ~0 when idle |
| Malware gate, CloudFront and FIS behind flags (`malware_gate`, `cdn_distribution`, `chaos_hooks`), off unless demonstrating | GuardDuty per-object tagging, CDN and chaos costs appear only when used |
| No WAF, no S3 access-log buckets, X-Ray on Lambdas only | Avoids fixed monthly charges that do not serve the brief (`security.md` §8) |

## 5. Tagging and cost allocation

- Provider `default_tags` (set in each env root): `Project=uc15`, `Env=<env>`, `ManagedBy=terraform`, `Repo=<owner/repo>`. ECS tasks inherit the service's tags (`propagate_tags = SERVICE`).
- Activate `Project` and `Env` as **cost allocation tags** in Billing (human, once) so spend can be filtered by tag. Note: activation applies to costs from that point on.
- Check for untagged resources: `aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Values=uc15` vs the Terraform state resource list.

## 6. Clean-up evidence (after the **final** demo — required by the rubric)

Save to `docs/evidence/final-cleanup/`:
1. Output of the teardown for `dev` (and `staging` if it exists): `terraform -chdir=infra/envs/dev destroy` after `make pause` and `malware_gate = false` (runbook §6; the Makefile has no `destroy` target yet, so capture the Terraform output).
2. `aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Values=uc15 --region ap-south-1` → empty (bootstrap excluded, then bootstrap destroyed last).
3. `aws ecs list-clusters`, `aws s3 ls | grep uc15`, `aws sqs list-queues --queue-name-prefix uc15`, `aws dynamodb list-tables`, `aws ec2 describe-vpc-endpoints --filters Name=tag:Project,Values=uc15` → nothing of ours.
4. `aws logs describe-log-groups --log-group-name-prefix /uc15` and `/aws/lambda/uc15` → empty (delete stragglers).
5. KMS key: scheduled for deletion (shows `PendingDeletion` with the 7-day window) — keys cannot be deleted instantly; record the date.
6. Billing screenshot a few days later showing charges stopped.

Final clean-up evidence status: **dev destroyed 2026-12-14** (233 resources, exit 0; malware gate removed first, 7 more). Evidence: `docs/evidence/final-cleanup/00-before.txt`, `01-terraform-destroy-dev.txt`, `02-after.txt` (no ECS, S3 data buckets, SQS, DynamoDB, Lambda, ECR, API Gateway, VPC, alarms, log groups or parameters left; KMS key `PendingDeletion` until 2026-12-21). Still to do: bootstrap destroy (state bucket + CI roles) and the billing check after 24 h.
