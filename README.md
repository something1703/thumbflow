# Thumbflow — UC15 Event-Driven, Scalable Image Processing Microservice

Users upload photos; a decoupled AWS pipeline turns them into thumbnails and scales its workers on queue depth.

**S3 upload event → SQS (+ dead-letter queue) → ECS Fargate workers → thumbnails in S3 + metadata in DynamoDB**, scaled on `ApproximateNumberOfMessagesVisible`, provisioned with Terraform and deployed by GitHub Actions — then proven with load tests, failure tests and a live visual dashboard.

> **Status:** in build. This README is a skeleton; the final version (architecture diagram, results, how-to) is produced in Phase 5. Track progress in [`PROGRESS.md`](PROGRESS.md).

## Why this exists

Resizing a photo is one line of code. Doing it reliably at any volume — a trickle at night, thousands in a burst — with no lost or duplicated work, no crash from a hostile file, and no servers idling in between, is the engineering problem. This project builds that system and measures it.

## Brief → implementation

| UC15 requirement | Implementation |
|---|---|
| S3 upload event → SQS with DLQ | `infra/modules/storage`, `infra/modules/messaging` |
| Fargate worker polls SQS, writes thumbnails to S3 | `services/worker`, `infra/modules/worker_service` |
| Scale on `ApproximateNumberOfMessagesVisible` | step scaling in `infra/modules/worker_service` |
| Metadata in DynamoDB | `infra/modules/metadata`, worker ledger |
| Terraform + CI pipeline | `infra/`, `.github/workflows/` |

## How it is evaluated

The course rubric (70 marks: architecture, AWS implementation, IaC, CI/CD, security, monitoring, cost, documentation, demo/viva) is mapped criterion by criterion — with where the evidence lives — in [docs/00-project-overview.md](docs/00-project-overview.md#how-we-are-graded-it317e-ese-rubric-70-marks-and-where-the-evidence-is).

## Documentation

| Doc | Contents |
|---|---|
| [Overview](docs/00-project-overview.md) | What, why, success criteria |
| [Architecture](docs/01-architecture.md) | Every component and its configuration |
| [Contracts](docs/02-contracts.md) | Keys, messages, schema, status machine, metrics, APIs |
| [Decisions](docs/03-decisions.md) | ADRs — why each choice was made |
| [UI spec](docs/04-ui-spec.md) | The live/replay visualisation |
| [Experiments](docs/05-experiments.md) | E1–E9 scaling and resilience evidence |
| [Runbook](docs/06-runbook.md) | Setup, operations, teardown, troubleshooting |
| [Well-Architected review](docs/07-well-architected.md) | Six pillars, HA, RPO/RTO, trade-offs |
| [Cost](docs/08-cost.md) | Pricing Calculator estimate, right-sizing, tagging, clean-up |
| [Viva question bank](docs/09-viva-question-bank.md) | SAA-C03-aligned questions with model answers |
| [Contributing](CONTRIBUTING.md) | Branching, commits, pull requests |
| [Phases](docs/phases/) | The five build phases with acceptance criteria |

## Quick start (once built)

```bash
export AWS_PROFILE=uc15-dev
make preflight
make bootstrap        # once: state bucket + GitHub OIDC roles
make github          # repository settings as code
make init up          # infrastructure (dev); ENV=staging for the parity environment
make image push deploy
make smoke            # one photo end to end
make destroy          # after evaluation
```

## Delivery pipeline (GitHub Actions, no stored credentials)

Every workflow assumes an AWS role through GitHub OIDC; the repository has no AWS secrets.

| Workflow | Trigger | What it does |
|---|---|---|
| `ci.yml` | every push and PR | ruff, mypy `--strict`, pytest (85 % gate), arm64 image build + Trivy, Terraform fmt / validate / tflint / checkov / `terraform test`, gitleaks; on PRs a plan for **dev and staging** as sticky comments. `ci-ok` is the required check on `main`. |
| `deploy-worker.yml` | `services/worker/**` on `main`, or manual | test → native arm64 build → Trivy + ECR scan gate → **rolling deploy** of both lanes → smoke → `build.json` (commit → digest → task-definition revisions) |
| `infra.yml` | `infra/**` on `main`, or manual (`env=staging`) | plan with the read-only role → **human approval** of the GitHub environment → apply of exactly that saved plan |

**Worker deployment strategy: rolling** ([ADR-026](docs/03-decisions.md)). `minimumHealthyPercent = 100`, `maximumPercent = 200`: new tasks start next to the old ones, and old tasks drain gracefully (SIGTERM → finish in-flight images → exit). Two automatic rollbacks: the **deployment circuit breaker** (tasks that fail to start or stay unhealthy) and a **CloudWatch alarm rollback** on the lane's `worker-error-rate` alarm (> 20 % of jobs failing for 2 minutes). Blue/green is not used for queue consumers: both colours would poll the same queue, so a "switch" would just be a rolling update at double cost. The upload API (Phase 4) deploys as a **canary** through CodeDeploy.

## Working with the coding agent

The agent reads [`CLAUDE.md`](CLAUDE.md) automatically. Typical session:

```
/preflight
/start-phase 1
… agent works through the phase …
/verify-phase 1
```
