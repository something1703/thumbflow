# 00 — Project overview: what we are building and why

## The problem in plain words

Any app where people upload photos needs small copies of each photo (thumbnails) so pages load fast. A phone photo is 3–10 MB; a gallery of 30 originals is hundreds of MB, 30 thumbnails are about 1 MB.

Resizing is one line of code. The engineering problem is doing it **reliably at any volume**:

- 2 uploads a minute at night, 5,000 in a burst after an event — with no servers sitting idle in between.
- No lost photos, no duplicate work, no crash or stall from one corrupt or hostile file.
- A system that can be rebuilt from scratch with one command and changed safely by a pipeline, not by clicking in a console.

## What we build (UC15)

A decoupled, event-driven pipeline:

1. A user uploads a photo to **S3** (through a small upload API that hands out short-lived, size-limited upload permissions).
2. The upload produces an **event** that lands in an **SQS queue** — a durable to-do list between "upload" and "work".
3. **Worker containers on ECS Fargate** take jobs off the queue, make thumbnails, and write them to S3.
4. Each photo's metadata and status are stored in **DynamoDB**.
5. The **number of workers follows the queue**: a long queue starts more workers; an empty queue scales them to zero, so idle cost is ~0.
6. Messages that keep failing move to a **dead-letter queue (DLQ)** instead of blocking everything else.
7. Everything is defined in **Terraform** and the worker is shipped by a **CI/CD pipeline** (GitHub Actions with OIDC — no stored keys).

## Why this design is "right" (the story we tell)

- **The queue is a shock absorber.** Uploads and processing are decoupled: a burst never overloads workers, it just waits in line while workers scale out.
- **At-least-once delivery is a fact of life.** S3 events and SQS standard queues can deliver duplicates. We make processing idempotent so duplicates are harmless — and we prove it.
- **Failure is designed for, not hoped against.** Corrupt files are rejected with a reason; unexplained failures land in the DLQ; workers finish in-flight work before shutting down; scaling in never kills a job.
- **We measure, not claim.** Every statement in the presentation is backed by a recorded run: scaling timelines, latency percentiles, chaos results, reconciliation that proves zero images were lost.

## What makes it stand out (without leaving the brief)

| Layer | What we add | Why an expert cares |
|---|---|---|
| Correctness | Idempotent ledger with leases, URL-decoding, S3 test-event handling, DLQ retention > source | These are the real failure modes of S3→SQS systems |
| Scaling | Required step policy on `ApproximateNumberOfMessagesVisible`, plus a measured comparison with backlog-per-task target tracking | Shows *why* the required metric behaves the way it does |
| Safety | Task scale-in protection, SIGTERM drain, deploy-time alarm rollback, FIS chaos | Proves no work is lost during scaling, Spot interruption or bad deploys |
| Security | Presigned POST limits, libvips untrusted-loader blocking, GuardDuty malware gate with tag-based access control, least-privilege IAM, confused-deputy conditions, KMS CMK, Parameter Store, private subnets + VPC endpoints | Untrusted uploads are a classic attack surface |
| Delivery | Rolling deploys for workers, canary deploys for the API, automatic rollback on alarms, dev + staging from the same code | Strategy chosen per workload, not by habit |
| Cost | Graviton + Fargate Spot, scale to zero, no NAT gateway, budget alarm, Pricing Calculator estimate, cost per 1,000 thumbnails | Real engineers justify spend |
| Evidence | Recorder, reconciliation, lab reports, live + replay UI | The scaling evidence deliverable, done properly |

## Brief → implementation map

| Brief item | Where it lives | Phase |
|---|---|---|
| 1. S3 upload event → SQS (+DLQ) | `infra/modules/storage`, `messaging`; `malware_gate=false` is the literal path, `true` routes the clean-scan event | 1 (4 for gate) |
| 2. Fargate worker polls SQS, writes thumbnails to S3 | `services/worker`, `infra/modules/compute`, `worker_service` | 2 |
| 3. Scale on `ApproximateNumberOfMessagesVisible` | `worker_service` scaling (`scaling_mode = "step_visible"`) | 2 (comparison mode in 4) |
| 4. Metadata in DynamoDB | `infra/modules/metadata`, ledger in worker | 1–2 |
| 5. Terraform + CI pipeline | `infra/**`, `.github/workflows/**` | 1, 3 |
| Deliverable: architecture diagram | `docs/architecture.svg` + Mermaid in README | 5 |
| Deliverable: IaC | `infra/` | 1–4 |
| Deliverable: worker code | `services/worker` | 2 |
| Deliverable: scaling evidence under load | `docs/experiments/`, recorded runs, UI replay | 5 |
| Deliverable: README | `README.md` | 5 |

## Requirements

**Functional**
- F1 Accept photo uploads (JPEG, PNG, WebP, ≤ 15 MiB) without giving users AWS credentials.
- F2 For every accepted upload produce thumbnails per spec (3 sizes × WebP + JPEG), metadata stripped, auto-rotated.
- F3 Record status, timings and output locations per image in DynamoDB; reject bad inputs with a reason.
- F4 Serve thumbnails over HTTPS through a CDN.
- F5 Reprocess existing images to a new thumbnail spec without affecting new uploads.

**Non-functional**
- N1 Scalability: workers scale on queue depth from 0 to `max_tasks` and back to 0.
- N2 Latency SLO: p95 upload-to-thumbnail ≤ 10 s under steady load once warm (measured in E1/E3).
- N3 Durability of work: zero lost images under duplicates, crashes, scale-in, Spot interruption and bad deploys (reconciliation proves it).
- N4 Availability: no single-AZ component in the data path; workers span two AZs.
- N5 Security: least privilege, no long-lived credentials, encryption at rest (KMS) and in transit (TLS), untrusted-input controls, scanning in CI.
- N6 Cost: ~0 when idle, budget alarm, cost per 1,000 thumbnails measured, everything deletable with one command.
- N7 Operability: dashboards, alarms with notifications, structured logs, runbook.

## How we are graded (IT317E ESE rubric, 70 marks) and where the evidence is

| # | Criterion (marks) | What the examiner looks for | Where we answer it | Phase |
|---|---|---|---|---|
| 1 | Problem understanding & architecture (8) | Problem statement, diagram **with AZs, subnets, data flow**, Well-Architected mapping, justified HA/scaling | This file (problem, requirements) · `architecture.svg` · `07-well-architected.md` · `03-decisions.md` · `01-architecture.md` §19–20 | 1 → 5 |
| 2 | AWS services implementation (12) | All mandatory services configured and integrated end to end; VPC/SG/subnets correct; works as specified | `01-architecture.md` · phase 2 + 4 evidence · live demo | 1–4 |
| 3 | IaC & automation (10) | Everything in Terraform, modular, parameterised, state management, env parity, repeatable create/destroy | `infra/` · two envs (ADR-027) · `tools/github_setup.sh` · teardown/rebuild evidence | 1, 3, 5 |
| 4 | CI/CD & deployment strategy (10) | Automated build/test/deploy, versioned artifacts, named strategy, **rollback demonstrated** | `.github/workflows/` · ADR-026 (rolling + canary) · E7 / E7b | 3, 4, 5 |
| 5 | Security & DevSecOps (8) | Least privilege, no hard-coded keys, **Parameter Store/Secrets Manager**, **KMS + TLS**, scanning, restricted SGs | `01-architecture.md` §3, §4a, §9 · ADR-023/024/025 · `security.md` · CI scans | 1–4 |
| 6 | Monitoring & reliability (7) | Logs + metrics, dashboards + alarms with notifications, **failure simulated and recovered in the demo**, health checks/auto-healing | `01-architecture.md` §15 · E5/E6 · live failure segment in `presentation.md` | 1, 3, 5 |
| 7 | Cost & hygiene (3) | **AWS Pricing Calculator estimate**, right-sizing/Free Tier, tagging, **cleanup after the demo** | `08-cost.md` · default tags · final teardown evidence | 1, 5 |
| 8 | Documentation & version control (5) | README with setup/architecture/run steps, meaningful commits, branching strategy, readable code | `README.md` · `CONTRIBUTING.md` · ADR-028 · git history | all |
| 9 | Demo & viva (7) | Live demo, trade-offs, **SAA-C03-aligned** answers, individual contribution | `presentation.md` · `09-viva-question-bank.md` · ADRs | 5 |

Hard rules from the rubric we must never break: hard-coded AWS keys anywhere in the repository cap criterion 5 at 2 marks; console-built infrastructure caps criterion 3; resources must be deleted after the final demo with evidence.

## The five phases

1. **Foundation** — repo, branching rules, tooling, remote state, CI identity, two-AZ network, KMS key, Parameter Store, buckets, queues + DLQs, S3→SQS event, DynamoDB, budget and alerts, first architecture diagram draft.
2. **Worker and autoscaling** — the worker (idempotent, safe, measured), container, ECS Fargate service configured from Parameter Store, rolling deploys, step scaling on queue depth; first end-to-end and first scaling run.
3. **CI/CD and observability** — GitHub Actions with OIDC (settings applied by script), quality and security gates, automated deploys with circuit breaker and alarm rollback, staging environment for parity, metrics, dashboard, alarms, auto-healing notifications.
4. **Hardening and delivery** — upload API with canary deploys, CloudFront, private networking mode, malware gate, backfill lane, backlog-per-task mode, FIS template, security review.
5. **Proof and presentation** — corpus, load generator, recorder, reconciliation, experiments E1–E9, realtime layer, the UI, Well-Architected review, cost estimate, README, diagram, viva preparation, presentation, final teardown.

## Success criteria (what "done" means for the whole project)

- A fresh account can be brought up with `make bootstrap && make up` and torn down with `make destroy`, with no manual console steps except confirming the SNS email subscription.
- A 5,000-image burst completes with **zero lost images** (reconciliation passes), services return to **0 tasks** afterwards, and the scaling timeline is recorded.
- Duplicate events, corrupt files, worker kills and a bad deploy each have a recorded run showing correct behaviour.
- Every number in the presentation traces to a file in `docs/experiments/` or `docs/evidence/`.
- Total AWS spend for the project stays under the budget set in Phase 1.

## Non-goals

No AI features, no user accounts, no product/business features, no multi-region, no Kubernetes. The UI visualises the pipeline; it is not an app in its own right.
