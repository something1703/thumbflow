---
description: Check AWS identity, region, quotas and tool versions before touching AWS
---

Run these checks and report a short table (check, result, OK/FAIL). Stop and tell the human if anything fails — do not continue with AWS work.

1. `aws sts get-caller-identity` → the `Account` must equal `expected_account_id` in `infra/envs/dev/terraform.tfvars` (or `terraform.tfvars.example` if tfvars does not exist yet — then ask the human for the account ID). The ARN must be a role or SSO session, not an IAM user with long-lived keys; warn if it is.
2. `aws configure get region` (or `$AWS_REGION`) → must equal `var.region` (default `ap-south-1`).
3. Tool versions: `terraform version` (>= 1.10), `docker buildx version`, `python3 --version` (3.12.x), `uv --version`, `node --version` (>= 22), `pnpm --version`, `gh --version`, `tflint --version`, `checkov --version`, `trivy --version`. Report missing tools with the install hint from `docs/06-runbook.md`.
4. Fargate quotas (report values, do not request increases):
   `aws service-quotas list-service-quotas --service-code fargate --query "Quotas[?contains(QuotaName, 'vCPU')].[QuotaName,Value]" --output table`
   Compare with `max_tasks × task_vcpu` for both services and warn if the quota is lower.
5. If `infra/envs/dev` is initialised: `terraform -chdir=infra/envs/dev plan -detailed-exitcode -lock=false` and report whether there is drift (exit code 2) — summarise, do not apply.
6. Cost guard: list ECS services in the project cluster with desired count > 0 and any SQS queue with messages, so nothing is left running by accident.

Finish with: current phase and next unchecked task from `PROGRESS.md`.
