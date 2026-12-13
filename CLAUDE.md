# CLAUDE.md — UC15 Event-Driven Thumbnail Pipeline

You are the engineering agent on a college DevOps project (use case **UC15**). Read this file fully at the start of every session, then read `PROGRESS.md` and the phase file you are working on. This file is the contract; `docs/` holds the detail.

---

## 1. Mission in one paragraph

Users upload photos that must become thumbnails. Build a **decoupled, event-driven pipeline on AWS** where an S3 upload produces an SQS message, containerised workers on **ECS Fargate** process the queue and write thumbnails back to S3, record metadata in **DynamoDB**, and **scale on queue depth** (`ApproximateNumberOfMessagesVisible`). Everything is provisioned with **Terraform** and the worker ships through a **CI pipeline**. Then **prove** it: load tests, failure tests and a live visual dashboard that shows the system working. The audience is an AWS expert (a "Golden Jacket"), so correctness, failure handling and evidence matter more than feature count.

## 2. The brief (verbatim — this is what we are graded on)

> **UC15 — Event-Driven, Scalable Image Processing Microservice** (Units 1, 4, 5 · CO1, CO4, CO5)
> Users upload photos that must be resized into thumbnails. Build a decoupled pipeline that scales workers based on queue depth.
> 1. S3 upload event → SQS queue (with dead-letter queue)
> 2. Containerized worker on ECS Fargate polls SQS and writes thumbnails to S3
> 3. Scale ECS service on SQS ApproximateNumberOfMessagesVisible
> 4. Store metadata in DynamoDB
> 5. Provision with Terraform and deploy worker via CI pipeline
>
> Services: S3, SQS, ECS (Fargate), ECR, DynamoDB, CloudWatch, IAM · Tools: Docker, Terraform, Python/Node.js, Git
> Deliverables: architecture diagram, IaC, worker code, scaling evidence under load, README
> Note: Use the AWS Free Tier where possible and delete resources after evaluation.

## 3. Scope guard — read before adding anything

Every file, resource and feature must pass the **relevance test**: it directly serves (a) one of the five brief points, (b) a brief deliverable, or (c) the *proof* layer (experiments, reconciliation, the live/replay UI that visualises the pipeline). If it does none of these, do not build it.

Explicitly **out of scope**: AI/ML features (tagging, captioning, embeddings, Rekognition, Bedrock), user accounts/auth systems, payments, multi-region, EKS, Step Functions, Kinesis, NAT gateways, any business/product framing beyond "users upload photos". Do not add services the docs do not name. If you believe something outside the docs is genuinely needed, stop and propose it with a one-paragraph ADR (see §9) instead of building it.

Extras that **are** in scope (each justified in `docs/03-decisions.md`): upload API with presigned POST, GuardDuty malware gate (behind a flag; brief-literal path stays available), CloudFront delivery, backfill queue, libvips engine, Graviton + Fargate Spot, deploy-time alarm rollback, experiments + FIS chaos, realtime UI — and, because the course rubric names them explicitly: a customer-managed **KMS** key, **SSM Parameter Store** for configuration, a **private-networking mode** with VPC endpoints, a second **staging** environment for parity, and a **CodeDeploy canary** for the upload API.

## 3a. How we are graded — keep this in mind on every task

The course rubric (IT317E ESE, 70 marks) is mapped criterion by criterion in `docs/00-project-overview.md` → "How we are graded". Every task you finish should leave evidence that a specific criterion can point to. Three rubric rules are absolute:
1. **Hard-coded AWS access keys anywhere in the repository cap Security at 2/8.** gitleaks must run in pre-commit and CI from Phase 1.
2. **Console-built infrastructure caps IaC.** Nothing is created by hand; even GitHub settings are applied by `tools/github_setup.sh`. The only manual clicks allowed: confirming the SNS email, the AWS Pricing Calculator estimate, activating cost allocation tags, the Well-Architected Tool review.
3. **All AWS resources must be deleted after the final demo, with evidence** (`docs/08-cost.md` §6).

## 4. Where things are

| Path | What |
|---|---|
| `PROGRESS.md` | Live tracker. Update it as you finish tasks. Source of truth for "where are we". |
| `docs/00-project-overview.md` | What and why, success criteria, brief mapping |
| `docs/01-architecture.md` | Every component with exact configuration values |
| `docs/02-contracts.md` | S3 key layout, message shapes, DynamoDB schema, status machine, metrics, env vars, API, WebSocket and timeline formats |
| `docs/03-decisions.md` | ADRs — why each choice was made. Add new ADRs here. |
| `docs/04-ui-spec.md` | Visual language and the five screens |
| `docs/05-experiments.md` | E1–E9 protocols, pass criteria, report format |
| `docs/06-runbook.md` | Setup, deploy, teardown, troubleshooting |
| `docs/07-well-architected.md` | Six-pillar mapping, HA, RPO/RTO, trade-offs |
| `docs/08-cost.md` | Pricing Calculator estimate, right-sizing, tagging, clean-up evidence |
| `docs/09-viva-question-bank.md` | SAA-C03-aligned questions with model answers |
| `CONTRIBUTING.md` | Branching, commit, PR and review rules (apply from commit one) |
| `docs/phases/phase-N-*.md` | The five build phases: tasks, acceptance criteria, evidence, pitfalls |
| `docs/evidence/phase-N/` | Proof captured at each phase gate (CLI output, JSON, screenshots) |
| `docs/experiments/` | Lab reports produced in Phase 5 |

Target repo layout (create it in Phase 1, extend per phase):

```
infra/bootstrap/          state bucket, GitHub OIDC provider, CI roles (local state, applied once)
infra/stack/              the whole environment as one module (called by every env root)
infra/envs/dev/           root: backend, providers, tfvars → calls infra/stack
infra/envs/staging/       root: same stack, staging tfvars and state key (parity, ADR-027)
infra/modules/<name>/     network, security (KMS + Parameter Store), storage, messaging, metadata,
                          compute, worker_service, observability, upload_api (incl. CodeDeploy),
                          delivery, malware_gate, backfill, realtime, chaos
services/worker/          Python package `thumbnailer` + Dockerfile + tests
services/upload_api/      Lambda (Python)
services/backfill_enqueue/ Lambda (Python)
services/realtime/        Lambdas: ws_connect, ws_disconnect, broadcast, events_relay, stats
tools/                    corpus, loadgen, recorder, reconcile, report, backfill_manifest
                          + small scripts: preflight.sh, status.py, smoke.py, bulk_put.py, github_setup.sh
web/                      React + Vite + TypeScript UI
.github/workflows/        ci.yml, infra.yml, deploy-worker.yml, deploy-lambdas.yml, web.yml
Makefile                  the single entry point for humans and for you
```

## 5. How to work (every session)

1. Run `/preflight` (or do its steps by hand): confirm AWS identity, account, region, tool versions. **Never** touch AWS if the account ID differs from `expected_account_id` in `infra/envs/dev/terraform.tfvars`.
2. Read `PROGRESS.md` → find the current phase and the first unchecked task.
3. Read that phase file and the docs sections it links. Do not skim the "Pitfalls" section.
4. For each task: **create the task branch (`CONTRIBUTING.md`) → plan briefly → implement → test locally → validate → (apply if infra) → verify with the acceptance command → commit (Conventional Commits) → open/merge the PR → tick it in `PROGRESS.md` with one line of evidence.**
5. Phases are sequential. Do not start Phase N+1 until every acceptance criterion of Phase N passes and its evidence is saved in `docs/evidence/phase-N/`. Use `/verify-phase N` to check.
6. If the docs are wrong or AWS behaves differently than described: do not silently diverge. Fix forward, then record what changed and why as an ADR in `docs/03-decisions.md` and a note in `PROGRESS.md`.
7. End every session by updating `PROGRESS.md` ("Last session" block): what was done, what is next, any open risks.

## 6. AWS safety rules (non-negotiable)

- **Account lock:** the AWS provider sets `allowed_account_ids = [var.expected_account_id]`. Never remove it.
- **Region lock:** `var.region` (default `ap-south-1`). Do not create resources in other regions except where a service requires it (none in this design).
- **Tags:** every resource gets `Project=uc15`, `Env=dev`, `ManagedBy=terraform` via provider `default_tags`. Anything not tagged `Project=uc15` is not ours — never modify or delete it.
- **Plan before apply:** always run `terraform plan`, summarise adds/changes/destroys, then apply. You may apply routine changes in `dev` yourself.
- **Stop and ask the human before:** any `destroy`; any plan that *replaces or deletes* a bucket, table, queue with messages, KMS key, or the state bucket; changes to `infra/bootstrap` (OIDC/CI roles); applying `staging`; turning `private_networking` on outside the planned demo week (interface endpoints bill hourly); anything else that creates recurring cost beyond the design (NAT gateway, larger task sizes, raising `max_tasks` above 20); requesting service quota increases; deleting objects or purging queues outside an experiment.
- **Never:** create NAT gateways, EC2 instances, RDS, or public S3 buckets; use or create IAM users or long-lived access keys; commit secrets, `.tfstate`, `.terraform/`, `.env`, generated corpora or the EICAR test file; run `terraform apply -auto-approve` against `infra/bootstrap`; disable `allowed_account_ids`, Block Public Access, or TLS-only bucket policies.
- **Cost hygiene:** services scale to zero when idle. After every load test confirm desired count returns to 0. Keep CloudWatch log retention at 14 days. The budget alarm must exist from Phase 1.
- **Secrets and config:** no credentials exist in this system. CI uses GitHub OIDC; local work uses the human's AWS CLI profile (`AWS_PROFILE`). Configuration lives in SSM Parameter Store under `/uc15/<env>/…` (written by Terraform); the alert email is a `SecureString` the human creates once. Never print credentials, never put config values directly into task definitions or code.

## 7. Engineering conventions

**Terraform**
- `terraform >= 1.10` (S3 backend with `use_lockfile = true`), AWS provider `~> 6.0`. Pin versions in `versions.tf` and commit `.terraform.lock.hcl`.
- One module per concern; modules never configure providers. Inputs typed with descriptions and `validation` blocks where useful; outputs documented.
- Naming: `${var.project}-${var.env}-<thing>` (e.g. `uc15-dev-live`). Bucket names add the account ID for global uniqueness.
- Feature flags as variables: `malware_gate` (bool), `scaling_mode` (`"step_visible"` | `"backlog_per_task"`), `private_networking` (bool; false for idle dev, true for staging and demo week), `chaos_hooks` (bool, default false).
- Environments: `infra/envs/dev` and `infra/envs/staging` contain only backend, providers and `tfvars` — all resources come from `infra/stack`. If you find yourself writing a resource in an env root, stop: it breaks parity.
- `terraform fmt`, `validate`, `tflint` and `checkov` must pass. Every checkov suppression is inline with a reason: `#checkov:skip=CKV_AWS_XXX: reason`.
- ECS services: `lifecycle { ignore_changes = [task_definition, desired_count] }` — CI owns the running revision, autoscaling owns the count (ADR-007).

**Python (worker, Lambdas, tools)**
- Python 3.12, `uv` for dependencies and lockfiles, `ruff` (lint + format), `mypy --strict` on `src/`, `pytest` (+ `moto` for AWS mocks, `hypothesis` for parsers).
- Structured JSON logs only, one event per line, always including `image_id`, `message_id`, `lane` where known. No `print`.
- Metrics via CloudWatch Embedded Metric Format (namespace `UC15/Pipeline`); names in `docs/02-contracts.md`. Do not invent new metric names without updating the contract.
- Settings come from environment variables parsed in one `config.py` (pydantic-settings); in ECS those variables are filled from Parameter Store via the task definition `secrets` block. No hard-coded ARNs, URLs or bucket names anywhere.
- Lambdas use AWS Lambda Powertools (logger, tracer, metrics) on `python3.12`, `arm64`.

**Containers**
- Multi-stage Dockerfile, `linux/arm64`, non-root user, read-only root filesystem with a writable `/tmp` volume, `initProcessEnabled`, container health check. Never tag `latest`; tags are `sha-<git sha>` and ECR is immutable.

**Web**
- React + Vite + TypeScript, pnpm, D3 modules for charts, hand-written SVG for the map, plain CSS with custom properties. **No UI component libraries and no Tailwind templates** — the look is specified in `docs/04-ui-spec.md` and must not drift toward generic dashboards.

**Git**
- Follow `CONTRIBUTING.md` from the first commit: one short-lived branch per task, Conventional Commits, PR per task (self-reviewed with the PR template before CI exists), merge without squashing, tag `v0.<phase>.0` at each phase gate. Never force-push `main`. The history is graded (rubric C8).

**Deployment strategies** (ADR-026): workers deploy **rolling** (circuit breaker + alarm rollback); the upload API deploys **canary** through a Lambda alias and CodeDeploy. Never point the API integration at `$LATEST`.

## 8. Definition of done (any task)

- Code is formatted, linted, typed and tested; tests cover the failure paths, not just the happy path.
- Infra is applied in `dev` and the task's acceptance command passes against real AWS.
- Docs match reality (contracts, architecture values, runbook steps). If you changed behaviour, you changed the doc in the same commit.
- `PROGRESS.md` ticked with one line of evidence (command + key output, or a path in `docs/evidence/`).

## 9. ADR format (for any deviation or new decision)

```
## ADR-0NN: <title>
- Status: accepted | superseded by ADR-0MM
- Context: what forced a decision (1–3 sentences)
- Decision: what we chose
- Alternatives: what we rejected and why
- Consequences: cost, risk, what this enables or forbids
- Evidence: link to measurement if any
```

## 10. Things that commonly go wrong here (read the phase files for more)

- S3 → SQS notification creation fails with "Unable to validate the following destination configurations" until the SQS queue policy allowing `s3.amazonaws.com` (with `aws:SourceArn` + `aws:SourceAccount`) exists → `depends_on` the policy.
- S3 sends an `s3:TestEvent` message when the notification is created. The worker must recognise and delete it.
- Object keys in S3 event notifications are URL-encoded (`+` for spaces). Decode with `unquote_plus`. Our key scheme avoids special characters entirely; keep it that way.
- Building on an x86 laptop without `--platform linux/arm64` produces `exec format error` on Graviton tasks.
- Autoscaling and CI both change the service; Terraform must ignore `desired_count` and `task_definition` or every apply fights them.
- A CloudWatch alarm left in `ALARM` from an earlier experiment will roll back every deploy that watches it. Reset/redrive before deploying.
- `aws_s3_bucket_notification` is authoritative for the whole bucket. With the malware gate on, GuardDuty needs EventBridge notifications enabled on the bucket — set `eventbridge = true` in that same resource or Terraform will switch it off.
- In GitHub OIDC, a job that uses `environment: dev` presents `sub = repo:OWNER/REPO:environment:dev`, not the branch ref. Trust policies must match.
- The originals bucket and table use the project KMS key: every role that reads/writes them (worker, upload API, GuardDuty plan role) needs KMS permissions *and* the key policy must allow it — a missing grant shows up as `AccessDenied` from S3/DynamoDB, not from KMS.
- Parameter Store injection happens at task start, through the **execution** role (`ssm:GetParameters` + `kms:Decrypt`). A missing permission makes tasks stop with `ResourceInitializationError`. Changing a parameter does not affect running tasks until they are replaced.
- Interface endpoints need private DNS enabled and an SG that allows 443 from the worker SG; without the S3 gateway endpoint, image pulls from ECR fail in private mode because layers are served from S3.
