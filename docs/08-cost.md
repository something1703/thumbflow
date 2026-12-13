# 08 — Cost estimate and resource hygiene

Rubric criterion 7 asks for an **AWS Pricing Calculator estimate**, right-sized/Free Tier resources, tagging, and **evidence of clean-up after the demo**. This file holds all four. Numbers marked *(fill)* are filled from the Pricing Calculator and from recorded runs — never guessed.

## 1. Scenario we estimate (one project month)

| Assumption | Value | Source |
|---|---|---|
| Region | ap-south-1 | ADR-022 |
| Images processed | 25,000 (experiments) + 1,000 (demo) | `05-experiments.md` |
| Average original size | 3 MB | corpus manifest |
| Average processing time per image | *(fill from E1)* s on 0.5 vCPU / 1 GB | E1 |
| Worker task-hours | *(fill from recorded runs: sum of task-seconds ÷ 3600)* | recorder `summary.json` |
| Spot share of task-hours | *(fill)* % | recorder |
| Private networking on | 5 days (demo week) in dev + 1 day staging | ADR-023 |
| Staging lifetime | 1 day | ADR-027 |
| CloudFront egress | < 5 GB | thumbnails are small |
| Log ingestion | *(fill from CloudWatch → Logs → usage)* GB | |
| GuardDuty scanned data | < 5 GB | E9 |

## 2. AWS Pricing Calculator (human task, Phase 5)

1. Open the AWS Pricing Calculator, create an estimate named **"UC15 thumbnail pipeline — project month"**, region **Asia Pacific (Mumbai)**.
2. Add one line per service below with the usage from §1. Use the "advanced" Fargate calculator with ARM64; add Spot and On-Demand as separate lines with their task-hour shares.
3. Group lines: *Compute*, *Storage & data*, *Messaging & APIs*, *Networking & delivery*, *Security*, *Observability*.
4. Save, copy the **public share link** into §3, and export the estimate (CSV/PDF) to `docs/evidence/phase-5/pricing-calculator.*`.

| Group | Service line | Usage driver | Monthly estimate |
|---|---|---|---|
| Compute | Fargate ARM64 Spot | task-hours × (0.5 vCPU, 1 GB) | *(fill)* |
| Compute | Fargate ARM64 On-Demand | task-hours × (0.5 vCPU, 1 GB) | *(fill)* |
| Compute | Lambda (API, realtime, backfill) | requests, GB-seconds | *(fill — likely within free usage)* |
| Storage & data | S3 Standard (originals, thumbnails, runs, site) | GB-month + PUT/GET requests | *(fill)* |
| Storage & data | DynamoDB on-demand | writes/reads, GB-month, PITR | *(fill)* |
| Storage & data | ECR | GB-month of images | *(fill)* |
| Messaging & APIs | SQS | requests (receives + sends + visibility changes) | *(fill)* |
| Messaging & APIs | API Gateway HTTP + WebSocket | requests, connection-minutes | *(fill)* |
| Messaging & APIs | EventBridge, S3 Batch Operations | rules (AWS service events), jobs + objects | *(fill)* |
| Networking & delivery | VPC interface endpoints | endpoints × AZs × hours + GB processed (demo week only) | *(fill)* |
| Networking & delivery | CloudFront | GB out + requests | *(fill)* |
| Security | KMS | 1 key-month + requests (reduced by S3 Bucket Key) | *(fill)* |
| Security | GuardDuty Malware Protection for S3 | GB scanned + objects tagged | *(fill — check free tier)* |
| Observability | CloudWatch | log ingestion/storage, custom metrics (EMF), Container Insights, alarms, dashboard | *(fill)* |
| Observability | AWS FIS | action-minutes | *(fill)* |
| | **Total** | | *(fill)* |

## 3. Results

- Pricing Calculator share link: *(fill)*
- Estimated project-month total: *(fill)*
- Measured cost per 1,000 thumbnails (from runs, ARM64 Spot/On-Demand mix): *(fill from E2/E4)*
- Same workload estimated on x86 On-Demand: *(fill)* → saving *(fill)* %
- Idle cost per day with `private_networking = false`: *(fill — expected ≈ KMS key share + storage)*
- Idle cost per day with `private_networking = true`: *(fill — interface endpoints dominate)*
- Actual spend for the project (Billing, filtered by tag `Project=uc15`): *(fill at the end)*

Note on Free Tier: AWS changed the Free Tier for accounts created from mid-2025 to a credit-based plan; check which plan your account is on (Billing → Free Tier) and record it here, because it changes how the estimate should be read.

## 4. Right-sizing and Free Tier choices

| Choice | Effect |
|---|---|
| Task size picked from E4 (smallest size meeting the SLO) | No over-provisioned vCPU/memory |
| Scale to zero, max tasks capped (10 dev / 4 staging) | No idle compute; bounded worst case |
| Fargate Spot + Graviton | Lower price per vCPU-hour |
| No NAT gateway, no load balancer | Removes the two classic always-on costs |
| On-demand DynamoDB, HTTP API (not REST API), Lambda for the API | Pay per request at low volume |
| CloudFront in front of thumbnails | Cheaper egress tier and fewer S3 GETs |
| ECR basic scanning (free) instead of enhanced | Scanning without per-image charges |
| Log retention 14 days, lifecycle rules on S3 | Storage does not grow unbounded |
| Interface endpoints only in demo week/staging | Security posture when it matters, ~0 when idle |

## 5. Tagging and cost allocation

- Provider `default_tags`: `Project=uc15`, `Env=<env>`, `ManagedBy=terraform`, `Repo=<owner/repo>`.
- Activate `Project` and `Env` as **cost allocation tags** in Billing (human, once) so spend can be filtered by tag. Note: activation applies to costs from that point on.
- Check for untagged resources: `aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Values=uc15` vs the Terraform state resource list.

## 6. Clean-up evidence (after the **final** demo — required by the rubric)

Save to `docs/evidence/final-cleanup/`:
1. `make destroy` output for `dev` (and `staging` if it exists).
2. `aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Values=uc15 --region ap-south-1` → empty (bootstrap excluded, then bootstrap destroyed last).
3. `aws ecs list-clusters`, `aws s3 ls | grep uc15`, `aws sqs list-queues --queue-name-prefix uc15`, `aws dynamodb list-tables`, `aws ec2 describe-vpc-endpoints --filters Name=tag:Project,Values=uc15` → nothing of ours.
4. `aws logs describe-log-groups --log-group-name-prefix /uc15` and `/aws/lambda/uc15` → empty (delete stragglers).
5. KMS key: scheduled for deletion (shows `PendingDeletion` with the 7-day window) — keys cannot be deleted instantly; record the date.
6. Billing screenshot a few days later showing charges stopped.
