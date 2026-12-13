# 06 — Runbook

How to set up, operate, tear down and debug the project. Commands assume the repo root and `AWS_PROFILE` set.

## 1. Prerequisites

| Tool | Version | Install hint |
|---|---|---|
| AWS CLI | v2 | https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html |
| Terraform | ≥ 1.10 | `tfenv` or HashiCorp apt/brew repo |
| Docker + buildx | recent | Docker Desktop or engine + `docker buildx` (QEMU for arm64 on x86: `docker run --privileged --rm tonistiigi/binfmt --install arm64`) |
| Python | 3.12 | `uv python install 3.12` |
| uv | recent | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| Node | ≥ 22 | `fnm`/`nvm`; then `corepack enable` for pnpm |
| GitHub CLI | recent | `gh auth login` |
| tflint, checkov, trivy | recent | brew/pipx/apt |
| jq, exiftool | any | used by scripts and E1 checks |

## 2. AWS access (human, once)

1. Prefer **IAM Identity Center (SSO)**: `aws configure sso --profile uc15-dev`, region `ap-south-1`. Then `export AWS_PROFILE=uc15-dev` and `aws sso login`.
2. If SSO is not available, use a role you assume with MFA. Do **not** create IAM users or access keys for this project.
3. `aws sts get-caller-identity` → put the account ID into `infra/envs/dev/terraform.tfvars` as `expected_account_id`.
4. Check region support once (Phase 1 task): ECS Fargate Spot ARM64, GuardDuty Malware Protection for S3, S3 Batch Operations, FIS in `ap-south-1`.
5. Check Fargate quotas: `aws service-quotas list-service-quotas --service-code fargate --output table`. If the On-Demand or Spot vCPU quota is below `max_tasks × 0.5`, lower `max_tasks` or ask the human to request an increase.

## 2a. One-time manual steps (the only ones allowed — rubric C3)
1. Create the GitHub repository; `gh auth login`.
2. Create the alert-email SecureString before the first apply (Phase 1.5a), re-encrypt under the project key after it exists.
3. Confirm the SNS subscription email.
4. Activate `Project` and `Env` as cost allocation tags in Billing.
5. Build the AWS Pricing Calculator estimate (Phase 5) and the Well-Architected Tool review.
Everything else is Terraform, scripts or pipelines.

## 3. Make targets (the interface)

| Target | Does |
|---|---|
| `make preflight` | identity/region/tools/quota checks (same as `/preflight`) |
| `make bootstrap` | `infra/bootstrap`: state bucket, OIDC provider, CI roles (asks for confirmation) |
| `make github` | run `tools/github_setup.sh`: repo variables, environments, branch protection, merge settings |
| `make init` / `plan` / `up` `[ENV=dev\|staging]` | `terraform -chdir=infra/envs/$ENV init/plan/apply` (default `dev`; staging asks for confirmation) |
| `make private-on` / `private-off` | set `private_networking` in the env's tfvars, apply, redeploy, smoke (on = demo week/staging only) |
| `make test` / `lint` | all Python, Terraform and web checks |
| `make image` / `push` | build `linux/arm64` worker image, push `sha-<gitsha>` |
| `make deploy` | local equivalent of the CI deploy (render task def from latest revision, update services, wait) |
| `make run-local` | run the worker container locally against the dev queue/buckets (debugging) |
| `make lambdas` | build Lambda zips (arm64) for the upload API, backfill and realtime functions |
| `make status` | queue depths, DLQs, desired/running tasks, alarm states, scaling mode, gate flag |
| `make smoke` | upload one known image through the API (or direct S3 in Phase 2), wait for `DONE`, verify outputs |
| `make corpus` | generate and upload corpora to `runs/corpus/` |
| `make record RUN=…` / `load RUN=… SHAPE=…` / `load-remote …` / `reconcile RUN=…` / `report RUN=…` | experiment tooling |
| `make redrive LANE=live` | start a DLQ → source message move task and watch it |
| `make backfill SPEC=2` | build manifest + create S3 Batch Operations job |
| `make ui-dev` / `ui-deploy` | Vite dev server against the dev stack / build + upload + invalidate |
| `make pause` | set both scalable targets' max capacity to 0 (emergency stop for cost) |
| `make resume` | restore max capacity from Terraform |
| `make destroy` | full teardown in the right order (asks for confirmation) |

## 4. First-time bring-up (order matters)

1. `make preflight`
2. `make bootstrap` (human confirms) → note outputs: state bucket, role ARNs.
3. Configure GitHub with `tools/github_setup.sh` (needs `gh auth login` and step 2): repo **variables** (`AWS_REGION`, `AWS_ACCOUNT_ID`, `PLAN_ROLE_ARN`, `DEPLOY_ROLE_ARN`, `APPLY_ROLE_ARN`, `TF_STATE_BUCKET`; never secrets), merge settings, environments `dev` and `staging` (you as required reviewer, `main` only) and protection on `main` (required check `ci-ok`, no force pushes, no deletions). Idempotent: re-run it any time; it prints the resulting settings. If `gh api repos/OWNER/REPO/actions/oidc/customization/sub` reports `use_immutable_subject: true`, put its `sub_claim_prefix` in `infra/bootstrap/terraform.tfvars` as `github_oidc_sub_prefix` before step 2.
4. `make init && make plan && make up` (Phase 1 resources).
5. Confirm the SNS email subscription (human clicks the link).
6. Phase 2: `make image push` with the first SHA → set `worker_image_tag` → `make up`.
7. From Phase 3 on, pushes to `main` deploy through GitHub Actions:
   - `ci.yml` — every push and PR: tests, Trivy, Terraform checks, gitleaks; PRs also get plan comments for dev and staging. `ci-ok` is the required check.
   - `deploy-worker.yml` — `services/worker/**` changed: test → arm64 build → Trivy + ECR scan gate → **rolling** deploy of both lanes (circuit breaker + error-rate alarm rollback) → smoke → `build.json` on the site bucket.
   - `infra.yml` — `infra/stack|modules|envs/**` changed: plan (read-only role; plan file kept in the state bucket) → **approve the `dev` environment in GitHub** → apply of exactly that plan. Staging: dispatch with `env=staging`.

## 5. Routine operations

- **Config change for the worker** (a setting): change the value in Terraform → `make up` updates the Parameter Store parameter → `aws ecs update-service --force-new-deployment` (or `make deploy ARGS=--force`) replaces tasks, which read the new value at start. No new image (ADR-025).
- **Task size / network change**: Terraform registers a new task definition revision → run the deploy workflow (or `make deploy`) to roll it out (ADR-007).
- **Re-run a worker deploy**: Actions → `deploy-worker (rolling)` → Run workflow (`env`, `experiment` only for chaos experiments). A deploy is refused while `/uc15/<env>/worker/CHAOS_HOOKS` is `on` unless `experiment=true`; locally `make deploy ARGS=--experiment`.
- **Rollback rehearsal (Phase 3.8 / E7)**: start a trickle (`tools/bulk_put.py --count 300 --rate 1`), then dispatch `deploy-worker` with `fault_mode=fail_all`. The `-failall` image fails every job, `uc15-<env>-worker-live-error-rate` goes to ALARM and ECS rolls back to the previous revision; the run succeeds only if that rollback happened. Images that hit 3 failures in the bad window land in the DLQ: redrive them (`aws sqs start-message-move-task`) once the alarm is `OK`.
- **Saved log queries**: CloudWatch → Logs Insights → Saved queries `uc15-<env>/…` (trace one image, slowest 20, rejections by reason, drain events, duplicates per minute). Dashboard: `uc15-<env>-pipeline`.
- **"task replaced" email**: ECS stopped a worker for a reason other than scale-in or a deployment (health check, crash, Spot interruption, manual stop) and started a replacement. Check the reason in the mail; nothing to do unless it repeats.
- **API release**: merge → `deploy-lambdas.yml` publishes a version → CodeDeploy canary (10 % for 5 min) → 100 % or automatic rollback. Watch it with `aws deploy get-deployment --deployment-id …`.
- **Staging**: `make up ENV=staging` (human-approved) → deploy with `env=staging` → `make smoke ENV=staging` → `make destroy ENV=staging`.
- **Switch scaling mode**: `scaling_mode = "backlog_per_task"` in tfvars → `make up` → confirm with `aws application-autoscaling describe-scaling-policies --service-namespace ecs`.
- **Toggle malware gate**: `malware_gate = true` → `make up`. Wait for the plan's resource status to become ACTIVE (EventBridge event or console) before uploading. Turning it off removes the tag-based bucket policy and restores the direct queue notification.
- **After every experiment**: `make status` must show 0 desired tasks and empty queues within ~5 minutes of the run ending.

## 6. Teardown (`make destroy [ENV=…]`)

After the **final evaluated demo**, follow `08-cost.md` §6 and keep the evidence — the rubric awards marks for it.

Order (the Make target does this; listed so you can do it by hand):
1. `make pause`; wait for tasks to stop.
2. Disable the malware gate (`malware_gate=false`, apply) so GuardDuty releases the bucket notification config.
3. `terraform -chdir=infra/envs/dev destroy` (buckets have `force_destroy`, ECR has `force_delete`).
4. Verify nothing tagged remains: `aws resourcegroupstaggingapi get-resources --tag-filters Key=Project,Values=uc15 --region ap-south-1`.
5. Only after evaluation is complete: `terraform -chdir=infra/bootstrap destroy` (state bucket has `prevent_destroy`; remove it deliberately, empty all versions, then destroy). Delete CloudWatch log groups created outside Terraform (e.g. by Lambda) if any remain.
6. Check Billing → Bills after 24 h for leftovers.

## 7. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `Unable to validate the following destination configurations` when creating the bucket notification | SQS queue policy missing or not yet applied | Add the `s3.amazonaws.com` statement with `aws:SourceArn`/`aws:SourceAccount`; `depends_on` the policy |
| Worker logs `s3:TestEvent` as unknown | Test event not handled | Recognise and delete it (contracts §4B) |
| `NoSuchKey` for keys with spaces/`+` | Key not URL-decoded | `unquote_plus`; keep the generated key scheme |
| Tasks stop with `exec format error` | amd64 image on ARM64 task | Build with `--platform linux/arm64` |
| `CannotPullContainerError` | No route to ECR (no public IP / no endpoints) or wrong tag | Check `assign_public_ip`, SG egress 443, the tag exists |
| Tasks stuck `PROVISIONING`/`PENDING` | Fargate Spot capacity or vCPU quota | Check service events; On-Demand weight keeps progress; check quotas |
| Service never scales from 0 | Alarm `INSUFFICIENT_DATA`/`OK`, wrong queue dimension, policy not attached | `describe-alarms`, check `QueueName` dimension and alarm actions |
| Scales out forever under steady load | Expected with the raw-depth step policy (ADR-006, E3) | Compare with `backlog_per_task`; tune steps/cooldown |
| Tasks killed mid-image on scale-in | Scale-in alarm only on visible, or protection not set | Use `visible + notVisible`; verify task protection calls in logs |
| Every deploy rolls back | A watched alarm stuck in `ALARM` (e.g. after E5/E7) | Fix the cause / let it return to `OK` before deploying |
| `terraform apply` reverts the deployed image or task count | Missing `ignore_changes` | `lifecycle.ignore_changes = [task_definition, desired_count]` |
| GitHub Actions `Not authorized to perform sts:AssumeRoleWithWebIdentity` | OIDC `sub` mismatch | PRs: `pull_request`; branch: `ref:refs/heads/main`; environments: `environment:dev`. Repos with immutable subjects send `repo:OWNER@ID/REPO@ID:…`: set `github_oidc_sub_prefix` in bootstrap |
| Presigned POST returns 403 `Policy Condition failed` | Field mismatch (Content-Type, key, size) or `file` not last | Send exactly the returned fields, `file` last |
| GuardDuty scans show `ACCESS_DENIED` | Tag-based deny also blocks GuardDuty | Exempt the plan role via `aws:PrincipalArn` |
| Gate on but nothing processed | Bucket notification flipped to `eventbridge=false` by Terraform | Set `eventbridge = true` in `aws_s3_bucket_notification` |
| Batch Operations job fails immediately | Manifest format/ETag, role permissions, Lambda response schema | Check the completion report in `runs/batch/reports/` |
| CloudFront `/t/...` returns 403 | OAC bucket policy missing or object truly missing | Check bucket policy for the distribution ARN; check the key |
| UI shows stale numbers | Stats cache or WebSocket disconnected | Check `Cache-Control: max-age=2`, reconnect indicator, `$connect` logs |
| Tasks stop with `ResourceInitializationError` (secrets) | Execution role lacks `ssm:GetParameters`/`kms:Decrypt`, or no `ssm` endpoint in private mode | Fix the role; add the endpoint |
| `AccessDenied` reading originals or the table | Missing KMS permission or key-policy grant for the role | Add `kms:Decrypt`/`GenerateDataKey` (via S3/DynamoDB) and the role to the key policy |
| Private mode: `CannotPullContainerError` / timeouts | Missing `ecr.dkr`/`ecr.api` endpoint, S3 gateway endpoint not on the private route table, private DNS off, endpoint SG blocks 443 | Check all four |
| CodeDeploy deployment stuck or failing immediately | AppSpec versions wrong, alias missing, alarms already in `ALARM` | Verify `CurrentVersion` = alias's version; reset alarms |
| API traffic still on the broken version after a "rollback" | Integration targets `$LATEST` instead of the alias | Point the integration at the alias ARN |
