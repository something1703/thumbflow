# Thumbflow — UC15 Event-Driven, Scalable Image Processing Microservice

Users upload photos; a decoupled AWS pipeline turns them into thumbnails and scales its workers on queue depth.

**S3 upload event → SQS (+ dead-letter queue) → ECS Fargate workers → thumbnails in S3 + metadata in DynamoDB**, scaled on `ApproximateNumberOfMessagesVisible`, provisioned with Terraform and deployed by GitHub Actions through OIDC, then proven with load tests, failure tests and a live/replay visual dashboard.

Course use case UC15 (IT317E). Region `ap-south-1`. Repository: `something1703/thumbflow`.

> **Status.** Phase 1 (foundation, tag `v0.1.0`) and Phase 2 (worker and autoscaling, tag `v0.2.0`) have passed their gates. The Phase 3 to 5 components described here exist in the repository (pipelines, upload API, malware gate, realtime layer, web UI, proof tooling); [`PROGRESS.md`](PROGRESS.md) is the source of truth for which gates have passed. Measured results are in the [proof section](#proof-experiments-and-evidence); the full project report is [docs/Thumbflow-Project-Report.pdf](docs/Thumbflow-Project-Report.pdf). The dev environment was destroyed after evaluation on 2026-12-14 (evidence in [docs/evidence/final-cleanup/](docs/evidence/final-cleanup/)); `make init up` rebuilds it from this repository.

## Why this exists

Resizing a photo is one line of code. Doing it reliably at any volume (a trickle at night, thousands in a burst) with no lost or duplicated work, no crash from a hostile file, and no servers idling in between is the engineering problem. This project builds that system and measures it. Design reasons are recorded as ADRs in [docs/03-decisions.md](docs/03-decisions.md).

## Architecture

![Thumbflow architecture v2](docs/architecture-v2.svg)

[`docs/architecture-v2.svg`](docs/architecture-v2.svg) shows both Availability Zones, public and private subnets, gateway and interface endpoints, the data flow, the scaling loop, both deployment paths, and which components sit behind a Terraform flag (drawn dashed). The first draft is kept as [`docs/architecture.svg`](docs/architecture.svg); a Mermaid version of the data flow is in [docs/01-architecture.md](docs/01-architecture.md) section 1.

How an image moves through the system:

1. The client calls `POST /api/v1/uploads` on the upload API (HTTP API → Lambda alias `live`). The API validates type and size, writes a ledger item `AWAITING_UPLOAD` (24 h TTL) and returns a **presigned POST** with exact key, size range 1 byte to 15 MiB, exact content type and 300 s expiry.
2. The client POSTs the file straight to the S3 **originals** bucket (`uploads/{image_id}/original.{ext}`, SSE-KMS with the project key).
3. **Gate off (default, the brief-literal path):** S3 sends `s3:ObjectCreated:*` for the `uploads/` prefix to the SQS **live** queue. **Gate on (`malware_gate`):** GuardDuty scans and tags the object and an EventBridge rule sends every scan result to the same queue; only clean objects are processed.
4. **ECS Fargate workers** (arm64 Graviton, Fargate Spot plus On-Demand, both AZs) long-poll the queue, claim the image in the DynamoDB ledger (conditional write with a lease, so duplicates are harmless), produce six outputs (3 sizes in WebP and JPEG, metadata stripped), write them to the **thumbnails** bucket under `t/{image_id}/v{spec}/` and mark the ledger `DONE`. Bad inputs become `REJECTED` with a reason; unexplained failures return to the queue and move to the **DLQ** after three receives.
5. CloudWatch alarms on `ApproximateNumberOfMessagesVisible` drive **Application Auto Scaling** from 0 to `max_tasks` and back to 0. Scale-in waits until nothing is queued, in flight or newly sent for three minutes, and tasks protect themselves while processing.
6. A DynamoDB stream feeds the **realtime layer** (WebSocket API + Lambdas) and `GET /v1/stats`; the web UI shows live or recorded runs.

## Brief → implementation

| UC15 requirement | Implementation | Code and docs |
|---|---|---|
| 1. S3 upload event → SQS queue (with dead-letter queue) | Originals bucket with `uploads/` prefix notification to the live queue; DLQ after 3 receives, 14-day retention, redrive policy, alarm. `malware_gate = true` routes the GuardDuty scan result instead | `infra/modules/storage`, `infra/modules/messaging`, `infra/modules/malware_gate`; architecture §4, §5, §7 |
| 2. Containerised worker on ECS Fargate polls SQS and writes thumbnails to S3 | Python package `thumbnailer` (libvips, idempotent ledger, graceful drain), multi-stage non-root read-only arm64 image, two ECS services (live, backfill) | `services/worker`, `infra/modules/compute`, `infra/modules/worker_service`; architecture §8, §9 |
| 3. Scale ECS service on `ApproximateNumberOfMessagesVisible` | Step scaling on that metric (`scaling_mode = "step_visible"`, default), scale-in on total backlog; `backlog_per_task` target tracking as the measured comparison | `infra/modules/worker_service/scaling.tf`; architecture §10, ADR-006, ADR-034 |
| 4. Store metadata in DynamoDB | `uc15-<env>-images` ledger: status machine, timings, outputs, GSI `by_run`, on-demand, KMS, PITR, TTL, stream | `infra/modules/metadata`, `services/worker`; contracts §5–6 |
| 5. Provision with Terraform and deploy the worker via a CI pipeline | One stack module (`infra/stack`) called by `infra/envs/dev` and `infra/envs/staging`; bootstrap for state and CI roles; GitHub Actions with OIDC | `infra/`, `.github/workflows/`; architecture §17, §19 |
| Deliverable: architecture diagram | `docs/architecture-v2.svg` | this README, `docs/architecture-v2.svg` |
| Deliverable: IaC | Modular Terraform, two environments, state in S3 with native locking, `terraform test` per module, repository settings as code | `infra/`, `tools/github_setup.sh` |
| Deliverable: worker code | `services/worker` (mypy strict, 85 % coverage gate) | `services/worker` |
| Deliverable: scaling evidence under load | Corpus, load generator, recorder, reconciliation, report tooling, lab reports | `tools/`, `docs/experiments/`, `docs/evidence/` |
| Deliverable: README | This file | |
| Note: Free Tier, delete after evaluation | Scale to zero, no NAT gateway, budget alarm, tags; teardown with evidence | `docs/08-cost.md`, [Teardown](#teardown) |

### Additions beyond the brief (each justified in an ADR, each behind a flag or optional)

| Addition | What it is | Flag or default | ADR |
|---|---|---|---|
| Upload API | HTTP API + Lambda issuing presigned POSTs; deployed as a **canary** (alias `live`, CodeDeploy `LambdaCanary10Percent5Minutes`, rollback on `api-5xx-rate` and `api-lambda-errors`) | always on | 012, 026 |
| Malware gate | GuardDuty Malware Protection for S3 plus tag-based read deny | `malware_gate`, off | 009 |
| CloudFront delivery | OAC to site, thumbnails and runs buckets, `/api/*` to the HTTP API, HSTS | `cdn_distribution`; false in dev while AWS verifies the account | 035 |
| Backfill lane | S3 Batch Operations → enqueue Lambda → separate queue, DLQ and service | always created, scales to 0 | 013, 020 |
| Second scaling mode | `backlog_per_task` target tracking | `scaling_mode` | 006 |
| Realtime layer and web UI | WebSocket fan-out of ledger changes, `GET /v1/stats`, React UI with five screens | always on | 016, 018 |
| UI host | The UI on one 0.25 vCPU Fargate task with a public IP while CloudFront is unavailable; `make web-url` prints its address | `web_host`; true in dev | 038 |
| FIS chaos | Template that stops 50 % of live worker tasks | `chaos_hooks`, off | 021 |
| Private networking | Tasks in private subnets, VPC interface endpoints, no internet route | `private_networking`; true in staging and demo week | 023 |
| Customer-managed KMS key, Parameter Store | One CMK for originals, tables, SecureString, logs, alerts; all configuration in `/uc15/<env>/...` | always on | 024, 025 |
| Staging environment | Same stack, different `tfvars`, to prove parity | applied on request, then destroyed | 027 |
| Load generator | ECS task `uc15-<env>-loadgen` that drives the public upload API | run on demand | none (proof tooling) |

## Quick start

Prerequisites: AWS CLI v2, Terraform 1.10 or newer, Docker with buildx, Python 3.12 with `uv`, Node 22 with pnpm, GitHub CLI, tflint, checkov, trivy, jq. Details and AWS access notes: [docs/06-runbook.md](docs/06-runbook.md) sections 1 and 2.

```bash
export AWS_PROFILE=<your profile>          # Makefile default is "default"; region ap-south-1

# one-time inputs (runbook 2a): copy infra/envs/dev/terraform.tfvars.example to terraform.tfvars
# and fill expected_account_id and github_repo; create the alert-email SecureString
# /uc15/dev/secure/alert-email with the AWS CLI (not in Git); copy backend.hcl.example to backend.hcl

make preflight        # identity, region, tool versions, Fargate quota, idle-cost check
make bootstrap        # once: state bucket, GitHub OIDC roles (asks for confirmation)
make github           # repository variables, environments, branch protection (tools/github_setup.sh)
make init plan up     # infrastructure for ENV=dev (ENV=staging asks first)
make image push deploy   # arm64 worker image -> ECR (sha-<git sha>) -> rolling deploy
make smoke            # one photo end to end, from 0 tasks; JSON evidence
make status           # queues, DLQs, services, scaling, alarms (ARGS="--watch 15")
```

Other targets that exist in the `Makefile` (`make help` lists them):

| Target | Does |
|---|---|
| `make test`, `make lint` | Python tests (85 % gate on the worker), `terraform test` per module, fmt, validate, tflint, checkov, ruff, mypy |
| `make corpus SET=mixed-v1` | Generate a seeded image corpus into the runs bucket |
| `make record RUN=<id>` / `make load RUN=<id> SHAPE=burst ARGS="--count 5000 --concurrency 64"` / `make load-remote ...` | Record a run; generate load locally or as an ECS task |
| `make reconcile RUN=<id>` / `make report RUN=<id>` | Prove `lost = 0`; charts and lab-report scaffold |
| `make redrive LANE=live` | Move DLQ messages back to the source queue |
| `make pause` / `make resume` | Emergency stop (max capacity 0) and restore |

Not in the Makefile (run directly): Lambda zips with `services/<name>/build.sh`; backfill with `uv run --project tools --python 3.12 python tools/backfill_manifest.py --env dev --spec 2 --create-job`; the web UI with `cd web && pnpm dev` (fixture mode, works offline).

Config changes to a worker setting are a Parameter Store change plus new tasks, with no image rebuild (ADR-025). The runbook ([docs/06-runbook.md](docs/06-runbook.md)) has routine operations, troubleshooting and the rollback rehearsals.

## CI/CD (GitHub Actions, no stored credentials)

Every workflow assumes an AWS role through GitHub OIDC; the repository has no AWS secrets (`gh secret list` is empty, see [docs/evidence/phase-3/01-no-stored-credentials.txt](docs/evidence/phase-3/01-no-stored-credentials.txt)). Repository settings, environments and branch protection are applied by `tools/github_setup.sh`.

| Workflow | Trigger | What it does |
|---|---|---|
| `ci.yml` | every push and PR | ruff, mypy `--strict`, pytest (85 % gate), arm64 image build + Trivy, Terraform fmt / validate / tflint / checkov / `terraform test`, gitleaks over history; on PRs a plan for **dev and staging** as sticky comments. `ci-ok` is the required check on `main` |
| `deploy-worker.yml` | `services/worker/**` on `main`, or manual | test → native arm64 build → Trivy + ECR scan gate → **rolling deploy** of both lanes → smoke from 0 tasks → `build.json` (commit → image digest → task-definition revisions) |
| `deploy-lambdas.yml` | `services/upload_api`, `backfill_enqueue`, `realtime` on `main`, or manual | Upload API: publish version → CodeDeploy **canary**. Backfill and realtime Lambdas: plain code update |
| `infra.yml` | `infra/**` on `main`, or manual (`env=staging`) | plan with the read-only role → **human approval** of the GitHub environment → apply of exactly that saved plan |
| `web.yml` | `web/**` on `main`, or manual | pnpm lint, typecheck, Vitest, build, Playwright smoke on a fixture build → sync to the site bucket → CloudFront invalidation when the distribution exists |

Deployment strategies ([ADR-026](docs/03-decisions.md)):

- **Workers: rolling.** `minimumHealthyPercent = 100`, `maximumPercent = 200`, graceful drain (SIGTERM → finish in-flight images → exit). Two automatic rollbacks: the ECS **circuit breaker** and a **CloudWatch alarm rollback** on `worker-error-rate` (more than 20 % of jobs failing for 2 minutes). Blue/green does not apply to a queue consumer: both colours would poll the same queue.
- **Upload API: canary.** Alias `live` moves 10 % of requests to the new version for 5 minutes, then 100 %, and rolls back when `api-5xx-rate` or `api-lambda-errors` fires. The API integration targets the alias, never `$LATEST`.
- **Terraform: approval-gated.** The saved plan file lives in the private state bucket; the apply job applies that file and nothing else.

Rollback rehearsals: `deploy-worker.yml` with `fault_mode=fail_all` (E7) and `deploy-lambdas.yml` with `fault_mode=api_5xx` (E7b).

## Proof: experiments and evidence

Index and common protocol: [docs/experiments/README.md](docs/experiments/README.md). Full protocols and pass criteria: [docs/05-experiments.md](docs/05-experiments.md). Every run is recorded (2-second samples plus CloudWatch series), reconciled (`lost = accepted - (done + rejected + in DLQ + failed)` must be 0) and written up as a lab report. Experiments not run for this submission are listed in ADR-037.

| ID | Experiment | Lab report | Result |
|---|---|---|---|
| E1 | Baseline: per-stage latency at low load | not run (ADR-037) | single upload 1.6 s end to end (Phase 4 smoke) |
| E2 | Burst, 0 → N → 0 on `ApproximateNumberOfMessagesVisible` | [E2-burst](docs/experiments/E2-burst.md) | **pass**: 1,220 accepted, 1,220 DONE, 0 lost; 0 → 8 → 10 → 0 tasks; 14.2 img/s; $0.0075 per 1,000 |
| E3 | Step scaling on visible messages vs backlog per task | not run (ADR-037) | — |
| E4 | libvips vs Pillow, and task size per cost | not run (ADR-037) | — |
| E5 | Poison inputs, crash to DLQ, redrive | [E5-poison](docs/experiments/E5-poison.md) | **pass**: 24/24 undecodable files REJECTED with correct codes (CORRUPT, UNSUPPORTED_FORMAT, TOO_MANY_PIXELS), 0 lost; DLQ redrive proven in Phase 2 |
| E6 | FIS stops half the workers mid-burst | not run (ADR-037) | — |
| E7 | Bad worker deploy, rolling rollback | [evidence](docs/evidence/phase-3/06-rollback.json) | **pass**: alarm rollback with no human action; 1,166/1,166 DONE, 0 lost |
| E7b | Bad API release, canary rollback | not run (ADR-037) | — |
| E8 | Backfill isolation from the live lane | not run (ADR-037) | — |
| E9 | Malware gate on EICAR, latency cost | [E9-gate-on](docs/experiments/E9-gate-on.md), [EICAR](docs/evidence/phase-4/gate-eicar.txt) | **pass**: EICAR REJECTED/MALWARE in ~2 s, admin read denied; 469/469 clean DONE, 0 lost |

Evidence captured per phase is in `docs/evidence/phase-N/` (raw CLI output, JSON, screenshots), indexed by `docs/evidence/phase-N/SUMMARY.md` where a gate has passed. Already on file: Phase 2 failure paths (bad inputs, duplicates, DLQ and redrive, drain, auto-healing) and a first 1,000-image scaling run; the Phase 3 rollback rehearsal; the E9 EICAR upload ([docs/evidence/phase-4/gate-eicar.txt](docs/evidence/phase-4/gate-eicar.txt)); web UI screenshots ([docs/evidence/phase-5/ui/](docs/evidence/phase-5/ui/)).

Monitoring: dashboard `uc15-<env>-pipeline` (queue depth per lane, oldest message age, desired vs running tasks, throughput by outcome, end-to-end latency percentiles, alarm states); alarms to an SNS email topic for DLQ not empty, oldest message age, error rate, SLO latency, API 5xx and Lambda errors; an EventBridge notification when ECS replaces a task; saved Logs Insights queries; structured JSON logs and EMF metrics in namespace `UC15/Pipeline`.

## Security summary

Full control-by-control description with evidence links: [docs/security.md](docs/security.md).

- **No credentials in the repository or in CI.** GitHub OIDC with three roles (`plan`, `deploy`, `apply`) pinned to exact subjects; gitleaks in pre-commit and CI; the provider is locked to one account ID. The one open risk is local: the human's AWS CLI profile is an IAM user key.
- **Least privilege.** Separate task and execution roles per lane, one role per Lambda, every policy scoped to its queue, prefixes, table and key; KMS use only through S3, DynamoDB and SSM (`kms:ViaService`); no ECS Exec.
- **Encryption.** One customer-managed key (rotation on) for the originals bucket, tables, SecureString parameters, logs and alerts; SSE-S3 where content is public by design; every bucket denies non-TLS requests; Block Public Access on every bucket.
- **Untrusted uploads.** Presigned POST limits enforced by S3, magic-byte allowlist, pixel limit before decode, libvips untrusted loaders blocked, EXIF/GPS stripped, non-root read-only containers, optional GuardDuty malware gate with tag-based read deny.
- **Network.** Workers have no ingress; egress is TCP 443 only. Private mode removes the internet route and uses VPC endpoints. No NAT gateway.
- **Configuration.** Parameter Store under `/uc15/<env>/...`; the alert email is a `SecureString`.
- **Known gaps** (listed with plans in `security.md` section 8): CloudFront not created until AWS verifies the account (ADR-035), WebSocket stage logs off (ADR-036), default CloudFront certificate fixes the viewer TLS floor at `TLSv1`, unauthenticated public API by design, broad CI apply role in a shared account.

## Cost summary

Details, unit prices and the Pricing Calculator estimate: [docs/08-cost.md](docs/08-cost.md).

- **Idle is close to zero** with `private_networking = false`: services at 0 tasks, no NAT gateway, no load balancer, on-demand DynamoDB, pay-per-request APIs. Fixed costs are the KMS key and small storage.
- **Compute prices used** (Fargate ARM64, ap-south-1): US$0.02383 per vCPU-hour and US$0.00261 per GB-hour. A worker task (0.5 vCPU, 1 GB) costs US$0.014525 per task-hour On-Demand; Spot is assumed to be a 70 % discount.
- **Interface endpoints** (private mode) bill hourly; they are on only in demo week and staging.
- **Guards:** budget `uc15-<env>-monthly` (default US$25), max tasks capped (10 live, 4 backfill in dev), 14-day log retention, tags `Project`, `Env`, `ManagedBy`, `Repo` on everything.
- Estimated project month: <!-- Pricing Calculator total -->. Measured cost per 1,000 thumbnails: <!-- E2 cost per 1,000 -->.

## Teardown

Resources must be deleted after the final evaluation, with evidence ([docs/08-cost.md](docs/08-cost.md) section 6, [docs/06-runbook.md](docs/06-runbook.md) section 6):

1. `make pause`; wait for tasks to stop.
2. Set `malware_gate = false` and apply, so GuardDuty releases the bucket notification.
3. `terraform -chdir=infra/envs/dev destroy` (and `staging` if it exists). Buckets use `force_destroy`, ECR `force_delete`. The Makefile has no `destroy` target; use the Terraform command.
4. Verify nothing tagged `Project=uc15` remains: `aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Values=uc15 --region ap-south-1`.
5. After evaluation only: destroy `infra/bootstrap` (the state bucket has `prevent_destroy`; remove it deliberately). The shared GitHub OIDC provider belongs to another project and is not touched (ADR-030).
6. Save the outputs under `docs/evidence/final-cleanup/` and check Billing a day later.

## Repository layout

```
infra/bootstrap/            state bucket, GitHub OIDC reference, CI roles (local state, applied once)
infra/stack/                the whole environment as one module
infra/envs/dev|staging/     backend, providers and tfvars only; call infra/stack
infra/modules/              network, security (KMS + Parameter Store), storage, messaging, metadata, compute,
                            worker_service, observability, upload_api (incl. CodeDeploy), delivery,
                            malware_gate, backfill, realtime, chaos, loadgen
services/worker/            Python package thumbnailer + Dockerfile + tests
services/upload_api/        upload API Lambda (presigned POST, image status)
services/backfill_enqueue/  Batch Operations enqueue Lambda
services/realtime/          WebSocket and stats Lambdas (ws_connect, ws_disconnect, broadcast, events_relay, stats)
tools/                      corpus, loadgen, recorder, reconcile, report, backfill_manifest, smoke, status,
                            deploy_worker, github_setup.sh, preflight.sh and other scripts
web/                        React + Vite + TypeScript UI (live and replay)
.github/workflows/          ci, infra, deploy-worker, deploy-lambdas, web
docs/                       specification, ADRs, runbook, experiments, evidence, diagrams
Makefile                    entry point for humans and the coding agent
```

## Documentation

| Doc | Contents |
|---|---|
| [Overview](docs/00-project-overview.md) | What, why, success criteria, rubric mapping |
| [Architecture](docs/01-architecture.md) | Every component and its configuration |
| [Diagram v2](docs/architecture-v2.svg) | Current architecture diagram |
| [Contracts](docs/02-contracts.md) | Keys, messages, schema, status machine, metrics, APIs |
| [Decisions](docs/03-decisions.md) | ADRs: why each choice was made |
| [UI spec](docs/04-ui-spec.md) | The live and replay visualisation |
| [Experiments](docs/05-experiments.md), [index](docs/experiments/README.md) | E1 to E9 protocols and lab reports |
| [Runbook](docs/06-runbook.md) | Setup, operations, teardown, troubleshooting |
| [Well-Architected review](docs/07-well-architected.md) | Six pillars, HA, RPO/RTO, trade-offs |
| [Cost](docs/08-cost.md) | Pricing Calculator estimate, right-sizing, tagging, clean-up |
| [Security](docs/security.md) | IAM, KMS, TLS, upload controls, malware gate, scans, known gaps |
| [Viva question bank](docs/09-viva-question-bank.md) | SAA-C03-aligned questions with model answers |
| [Contributing](CONTRIBUTING.md) | Trunk-based flow, Conventional Commits |
| [Phases](docs/phases/) | The five build phases with acceptance criteria |
| [Progress](PROGRESS.md) | Live tracker, deviations log |

How the project is graded: the course rubric (70 marks) is mapped criterion by criterion, with where the evidence lives, in [docs/00-project-overview.md](docs/00-project-overview.md#how-we-are-graded-it317e-ese-rubric-70-marks-and-where-the-evidence-is).

## Working with the coding agent

The agent reads [`CLAUDE.md`](CLAUDE.md) automatically. Typical session: `/preflight`, `/start-phase N`, work through the phase, `/verify-phase N`.

## Branching and history

Trunk-based: small Conventional Commits directly on `main`, protected by pre-commit hooks and CI, phase-gate tags `v0.<phase>.0` ([CONTRIBUTING.md](CONTRIBUTING.md), ADR-029, ADR-032).
