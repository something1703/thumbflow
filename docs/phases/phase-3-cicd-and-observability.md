# Phase 3 — CI/CD and observability

**Goal:** every change reaches AWS through a reviewed, tested, scanned pipeline with no stored credentials, and every deploy is protected by automatic rollback. The system reports its own health through metrics, a dashboard and alarms.

**Brief coverage:** item 5 ("deploy worker via CI pipeline"), CloudWatch, IAM; supports "scaling evidence" with dashboards.

**Rubric coverage:** C3 (environment parity, automation of repo settings), C4 (automated build/test/deploy, versioned artifacts, rolling strategy, rollback), C5 (scanning, no stored keys), C6 (dashboards, alarms with notifications, auto-healing alerts), C8 (protected branches, PR flow).

**Read first:** `01-architecture.md` §9 (deployment settings), §15, §17, §19 · ADR-007, 014, 015, 017, 025, 026, 027, 028 · `06-runbook.md` §4–5 · `CONTRIBUTING.md`.

---

## Tasks

### 3.1 GitHub setup as code (`tools/github_setup.sh`)
- The human creates the repository and runs `gh auth login`; everything else is applied by the script with `gh api` so repository configuration is reproducible (rubric: no manual setup):
  - repo **variables** (not secrets): `AWS_REGION`, `AWS_ACCOUNT_ID`, `PLAN_ROLE_ARN`, `DEPLOY_ROLE_ARN`, `APPLY_ROLE_ARN`;
  - environments `dev` and `staging`, each with the human as required reviewer and deployments limited to `main`;
  - branch protection on `main`: PR required, required status checks = the CI jobs below, linear history off, no force pushes, no deletions;
  - merge settings: allow merge commits and rebase merges, disable squash (keeps meaningful commits, `CONTRIBUTING.md`).
- The script is idempotent and prints the resulting settings (`gh api repos/{owner}/{repo}/branches/main/protection`, `…/environments`) for evidence.
- Confirm `gh secret list` shows **no** AWS secrets.

### 3.2 `ci.yml` — on `pull_request`
Jobs (path-filtered with `dorny/paths-filter` or equivalent; all use `permissions: { contents: read, id-token: write, pull-requests: write }` only where needed):
1. **python**: per package (`services/worker`, later Lambdas and tools): `uv sync --frozen`, ruff, ruff format check, mypy strict, pytest with coverage summary in the job summary.
2. **container**: `docker buildx build --platform linux/arm64` (no push) + **Trivy** image scan, fail on CRITICAL with a fix available; upload SARIF to code scanning.
3. **terraform**: `fmt -check -recursive`, `init -backend=false` + `validate` per root, `tflint --recursive`, `checkov -d infra` (fail on any unsuppressed finding), `terraform test` per module.
4. **secrets**: gitleaks over the full PR diff (fails on any finding).
5. **plan**: assume `PLAN_ROLE_ARN` via `aws-actions/configure-aws-credentials` (OIDC), `terraform plan -lock=false -no-color` for **both** `infra/envs/dev` and `infra/envs/staging` (matrix), post one **sticky PR comment** per environment with the summary line and a collapsible full plan. A diff between the two plans that is not explained by `tfvars` is a parity bug.
- `concurrency: ci-${{ github.ref }}`, cancel in progress.

### 3.3 `infra.yml` — on push to `main` touching `infra/**` (and manual dispatch with input `env: dev|staging`)
- `plan` job (deploy-safe read) → artifact the plan file.
- `apply` job with `environment: <env>` (requires approval) assuming `APPLY_ROLE_ARN`, applies **the saved plan file** (not a fresh plan). Push to `main` targets `dev`; `staging` only via manual dispatch.
- `concurrency: infra-<env>` (never two applies at once per environment), no cancel-in-progress.

### 3.4 `deploy-worker.yml` — on push to `main` touching `services/worker/**` (and manual dispatch with inputs `env: dev|staging`, `experiment: bool`)
Strategy: **rolling** (ADR-026) — the workflow name, job summary and README say so explicitly.
1. Test job (same as CI python job).
2. Build `linux/arm64` (use a native ARM runner such as `ubuntu-24.04-arm` if available for the repo; otherwise QEMU via `docker/setup-qemu-action`) and push `sha-${{ github.sha }}` to ECR (assume `DEPLOY_ROLE_ARN`).
3. Gate: wait for the ECR basic scan (`aws ecr wait image-scan-complete`) and fail on CRITICAL findings; Trivy result from CI must also be clean.
4. For each lane: download the **latest** task definition revision of the family, strip read-only fields, render the new image (`aws-actions/amazon-ecs-render-task-definition`), **refuse** if `CHAOS_HOOKS=on` unless `experiment == true`, deploy with `aws-actions/amazon-ecs-deploy-task-definition` (`wait-for-service-stability: true`).
5. Write `build.json` (commit, image digest, task-def ARNs, deployed_at, run URL) to the site bucket.
6. Run `make smoke`. If smoke fails, the job fails (the service-level rollback is handled by ECS; this is the pipeline-level signal).
7. Job summary: SHA → digest → revisions → smoke result → duration.

### 3.5 Deployment safety in Terraform
- `deployment_circuit_breaker { enable = true, rollback = true }` (already) and `alarms { alarm_names = [aws_cloudwatch_metric_alarm.worker_error_rate.alarm_name], enable = true, rollback = true }` on both services.
- `worker-error-rate` alarm: metric math `100 * errors / MAX([total, 1])` over the EMF `Processed` metric (`Outcome=Error` vs all outcomes) for the lane, period 60 s, 2 of 2 datapoints > 20, `treat_missing_data = notBreaching`.

### 3.6 Observability (`modules/observability` part 2)
- Alarms: `worker-error-rate` (per lane), `slo-latency` (p95 `EndToEndMs` > `var.slo_p95_ms`, default 10000, 5 of 5 minutes, only meaningful under load → `notBreaching`).
- Dashboard `uc15-dev-pipeline` from a `templatefile` JSON (widgets listed in architecture §15). Include alarm status widget and text widget linking to the runbook.
- CloudWatch Logs Insights saved queries (`aws_cloudwatch_query_definition`): "trace one image_id across logs", "slowest 20 images", "rejections by reason", "drain events", "duplicates per minute".
- All log groups: retention 14 days (enforce with a checkov/tflint rule or a Terraform test).
- **Auto-healing notification**: EventBridge rule on `ECS Task State Change` with `lastStatus = STOPPED` for the project cluster, excluding scale-in and deployment stops (`stoppedReason`/`stopCode` filters) → SNS alert "task replaced: <reason>". This makes self-healing visible as an email during the live demo.

### 3.7 Smoke test hardening
`tools/smoke.py` used by `make smoke` and CI: idempotent, prints a JSON result, exit code meaningful, timeout covers scale-from-zero (≤ 6 min), cleans up nothing it shouldn't (leave the record — it is evidence).

### 3.8 Rollback rehearsal (small E7)
Build a `FAULT_MODE=fail_all` image (build arg; worker raises a retryable error for every job) via manual dispatch with a steady trickle of uploads (1 img/s from `bulk_put.py`), confirm the error-rate alarm trips and ECS rolls back to the previous revision. Record times. Then confirm the alarm returns to `OK`. (The recorded, charted version is E7 in Phase 5.)

### 3.9 Staging parity run (**ask the human first** — it creates billable resources)
- Seed staging's SecureString (`/uc15/staging/secure/alert-email`), then dispatch `infra.yml` with `env=staging` → approve → applied (private networking on, smaller limits, per architecture §19).
- Dispatch `deploy-worker.yml` with `env=staging` → `make smoke ENV=staging` passes.
- Save evidence: both plans side by side (only variable-driven differences), staging resources listed by tag `Env=staging`, smoke result.
- Destroy staging (`make destroy ENV=staging`, human-approved) and save the empty tag query. Recreate on demand later.

### 3.10 Docs
Update `06-runbook.md` (GitHub setup script, rolling out config changes through Parameter Store, re-running a deploy, staging up/down), the architecture diagram (CI/CD path, two environments), and `PROGRESS.md`. Tag `v0.3.0` at the gate.

---

## Acceptance criteria (run `/verify-phase 3`)

| # | Criterion | How to verify |
|---|---|---|
| 1 | No long-lived credentials | `gh secret list` has no AWS keys; CloudTrail shows `AssumeRoleWithWebIdentity` for each role from GitHub (`aws cloudtrail lookup-events --lookup-attributes AttributeKey=EventName,AttributeValue=AssumeRoleWithWebIdentity`) |
| 2 | PR gate works | A PR shows all checks + plan comment; a deliberately failing commit (e.g. a ruff error) blocks merge (screenshot or `gh pr checks` output) |
| 3 | Infra flow | A Terraform change via PR → plan comment → merge → `apply` waits for approval → applies the saved plan |
| 4 | Worker flow | A worker change merged → new revision with `sha-<sha>` on both services → services stable → smoke `DONE` → `build.json` updated. Record merge-to-deployed time |
| 5 | Chaos guard | Dispatch with `CHAOS_HOOKS=on` and `experiment=false` is refused by the pipeline |
| 6 | Rollback | Rehearsal shows ECS service events with rollback to the previous revision, no human action, and no lost images for the trickle uploads |
| 7 | Dashboard | Dashboard renders with data from a small run (export PNG via `get-metric-widget-image` or screenshot) |
| 8 | Alarms at rest | All `uc15-dev-*` alarms `OK` (or `INSUFFICIENT_DATA` for SLO when idle) after the rehearsal |
| 9 | Log hygiene | Every `/uc15/*` and project Lambda log group has 14-day retention |
| 10 | Least privilege in CI | Deploy role cannot `terraform apply` (show an access-denied attempt on an IAM action, e.g. `aws iam list-roles` fails under the deploy role in a dry-run job) |
| 11 | Repo settings are code | `tools/github_setup.sh` output saved; re-running it is a no-op; branch protection and both environments match the script |
| 12 | Environment parity | PR shows plans for dev and staging; staging applied, smoke passed, destroyed — evidence of all three |
| 13 | Artifact versioning | ECR shows immutable `sha-*` tags only; `build.json` links commit → digest → task-def revision; old revisions retained for rollback |
| 14 | Named strategy | Workflow summary and README state "rolling" with the settings; ADR-026 referenced |
| 15 | Auto-healing alert | Re-run the Phase 2 hang test → "task replaced" email arrives |
| 16 | Secret scanning in CI | gitleaks job present and green on every PR; detection demonstrated with `gitleaks detect --no-git --source /tmp/leaktest` on a throwaway file **outside the repository**. Never commit even a fake key to test it — an examiner's scanner cannot tell it is fake, and a key in the repo caps Security at 2/8 |

## Pitfalls
- OIDC `sub` formats: PR → `repo:O/R:pull_request`; push to main → `repo:O/R:ref:refs/heads/main`; jobs with `environment:` → `repo:O/R:environment:dev`.
- `amazon-ecs-render-task-definition` expects a JSON without `taskDefinitionArn`, `revision`, `status`, `requiresAttributes`, `compatibilities`, `registeredAt`, `registeredBy`.
- QEMU ARM builds are slow; cache layers with `cache-from/cache-to type=gha`.
- An alarm watched by deployments that is already in `ALARM` causes immediate rollback — keep experiments' DLQ/error alarms separate from the deploy-watched alarm and reset after tests.
- `terraform plan` in CI must use the same Terraform version as local (pin with `hashicorp/setup-terraform`).

## Out of scope in this phase
Web deploy workflow (Phase 5), Lambda deploy workflow (Phase 4).

## Hand-off to Phase 4
Working pipelines. The deploy role was created in Phase 1 with Lambda-code-update, site-upload and CloudFront-invalidation permissions scoped by name pattern (architecture §17); confirm they match the real resource names created in Phase 4. Any change to bootstrap roles is a human-approved change.
