# Phase 1 — Foundation

**Goal:** a reproducible base. Branching rules from commit one, remote state, CI identity, a two-AZ network, the project KMS key and Parameter Store hierarchy, buckets, queues with DLQs, the S3 → SQS event, the metadata table, cost/alert guards, and a first architecture diagram — all in Terraform, verified against real AWS.

**Brief coverage:** item 1 (S3 upload event → SQS with DLQ), item 4 (DynamoDB exists), item 5 (Terraform; CI identity prepared).
**Rubric coverage:** C1 (diagram draft with AZs/subnets), C3 (modular, parameterised, remote state, env-ready layout), C5 (KMS, Parameter Store, TLS, gitleaks), C7 (tags, budget), C8 (branching from day one).

**Read first:** `CLAUDE.md` §3a, §5–7 · `CONTRIBUTING.md` · `01-architecture.md` §2–6 (incl. §4a), §8 (ECR only), §15, §17, §19 · `02-contracts.md` §1–2, §4A–B · ADR-004, 011, 015, 022, 023, 024, 025, 027, 028.

---

## Tasks

### 1.1 Repo scaffold and tooling
- `git init`, first commit on `main` containing only this kit (`chore: add project specification`). From the next task on, every task is a branch + PR per `CONTRIBUTING.md`.
- Create the layout from `CLAUDE.md` §4 (empty dirs get a `README.md` one-liner explaining purpose, not `.gitkeep`).
- `.gitignore` (provided), `.editorconfig`, `.pre-commit-config.yaml` with: `ruff`, `ruff-format`, `terraform_fmt`, `terraform_validate`, `terraform_tflint`, `checkov` (Terraform), `gitleaks`.
- `.tflint.hcl` with the AWS ruleset plugin.
- `Makefile` with at least: `preflight`, `bootstrap`, `init`, `plan`, `up`, `lint`, `test`, `status`. Targets call scripts in `tools/` rather than holding long shell logic.
- `infra/envs/dev/terraform.tfvars.example` documenting every variable; real `terraform.tfvars` is git-ignored.

### 1.2 Preflight and region check
- `tools/preflight.sh` implementing `/preflight` (identity, region, tool versions, Fargate quotas, idle-cost check).
- One-time region check, saved as evidence: confirm in `ap-south-1` the availability of Fargate Spot with ARM64, GuardDuty Malware Protection for S3, S3 Batch Operations and FIS (AWS docs "Regional availability" pages or a harmless `describe`/`list` call per service). If any is missing, stop and ask the human (ADR-022).

### 1.3 Bootstrap stack (`infra/bootstrap`, local state) — **ask the human before applying**
- Variables: `expected_account_id`, `region`, `github_repo` (`OWNER/REPO`), `project`.
- State bucket per `01-architecture.md` §4 (`prevent_destroy`).
- GitHub OIDC provider (`token.actions.githubusercontent.com`, audience `sts.amazonaws.com`; `thumbprint_list` only if the provider version requires it).
- Roles `uc15-gha-plan`, `uc15-gha-deploy`, `uc15-gha-apply` with the exact `sub` conditions from `01-architecture.md` §17 (apply role trusts **both** `environment:dev` and `environment:staging`) and `aud = sts.amazonaws.com`. Deploy permissions use `uc15-*` name patterns so they cover both environments, including the CodeDeploy and Lambda alias permissions needed in Phase 4. Deploy-role permissions reference resources **by predictable name/ARN pattern** (e.g. `arn:aws:ecs:${region}:${account}:service/uc15-dev/*`) so bootstrap does not depend on the env stack.
- Outputs: state bucket name, role ARNs. Write them into `docs/evidence/phase-1/bootstrap-outputs.json`.

### 1.4 Stack module and environment roots (`infra/stack`, `infra/envs/dev`, `infra/envs/staging`)
- `infra/stack`: the whole environment as one module — variables (typed, described, validated: `scaling_mode` in the allowed set, `region` regex, `monthly_budget_usd > 0`, CIDR validity), module wiring, outputs (bucket names, queue URLs/ARNs, table name, ECR repo URLs, key ARN, parameter path).
- `infra/envs/dev`: `versions.tf` (Terraform ≥ 1.10, AWS ~> 6.0), `backend.tf` (S3, `use_lockfile = true`, key `uc15/dev/terraform.tfstate`), `providers.tf` (`allowed_account_ids = [var.expected_account_id]`, `default_tags` per architecture §2), `main.tf` with a single `module "stack"` call, `terraform.tfvars.example`.
- `infra/envs/staging`: identical files except backend key `uc15/staging/terraform.tfstate` and its own `tfvars.example` (values from architecture §19). **Do not apply staging in this phase** — `terraform init` + `validate` + `plan` only.

### 1.5 `modules/network`
Per architecture §3: VPC, two public **and** two private subnets across two AZs (subnets cost nothing), route tables, S3 and DynamoDB gateway endpoints on all route tables, worker SG, VPC Flow Logs (reject-only, 14 days). Interface endpoints and the endpoint SG are created only when `private_networking = true` — implement the resources now behind `count`, enable and verify them in Phase 4. Outputs: VPC ID, subnet IDs per mode, SG IDs.

### 1.5a `modules/security` (KMS + Parameter Store)
- **Human first (before the first apply):** `aws ssm put-parameter --name /uc15/dev/secure/alert-email --type SecureString --value '<email>'` (encrypted with the default `aws/ssm` key, because the project key doesn't exist yet). **After** this module has created the project key, the human re-encrypts it under the CMK: `aws ssm put-parameter --name /uc15/dev/secure/alert-email --type SecureString --key-id alias/uc15-dev-data --overwrite --value '<email>'`. Terraform only *reads* it (data source) — it never manages the value.
- CMK `alias/uc15-<env>-data` per architecture §4a: rotation on, 7-day deletion window, key policy with `kms:ViaService` conditions; roles are added to the key policy as they are created in later phases (keep the policy in this module, fed by a list of role ARNs).
- Parameter hierarchy `/uc15/<env>/worker/*` and `/uc15/<env>/api/*` (`String`) written from Terraform locals that mirror `02-contracts.md` §7 — values that don't exist yet (queue URLs from this phase do) are added in the phase that creates them.
- Data source for the alert email consumed by the observability module.

### 1.6 `modules/storage`
Four buckets per architecture §4 with BPA, ownership controls, TLS-only policy; **originals use SSE-KMS with the project key and S3 Bucket Key**; the others SSE-S3; versioning + lifecycle on originals. Write `aws_s3_object` `site/config.json` placeholder (Phase 4 fills it properly) so the bucket is not empty.

### 1.7 `modules/messaging`
- Four queues per architecture §5, redrive + redrive-allow policies.
- Use a Terraform `precondition`/`validation` that fails if any DLQ retention ≤ its source queue retention.
- Live queue policy for S3 with `aws:SourceArn` and `aws:SourceAccount`.
- `aws_s3_bucket_notification` (gate-off form): `s3:ObjectCreated:*`, prefix `uploads/`, `depends_on` the queue policy. Design the resource so Phase 4 can switch it to `eventbridge = true` with no queue block via `var.malware_gate` (use a `dynamic "queue"` block).

### 1.8 `modules/metadata`
`images` table per architecture §6, **encrypted with the project key** (stream on now, consumers come later). Not the connections table yet (Phase 5).

### 1.9 `modules/compute` (part 1)
ECR repositories only (`worker`, `loadgen`) with immutable tags, scan on push, lifecycle policy. Cluster comes in Phase 2.

### 1.10 `modules/observability` (part 1)
SNS topic + email subscription (address from the SecureString data source, never from `tfvars`), AWS Budgets budget with notifications, DLQ-not-empty alarms for both lanes, oldest-message-age alarm for live. (Error-rate, SLO and the dashboard come in Phase 3.)

### 1.11 Terraform tests
`terraform test` files with `mock_provider "aws"` for `messaging` (redrive wiring, retention precondition, notification prefix) and `storage` (BPA on every bucket, versioning on originals, TLS policy present). Run in `make test`.

### 1.12 `make status` (v1)
`tools/status.py`: queue attributes for all four queues (`ApproximateNumberOfMessages`, `…NotVisible`, `…Delayed`), alarm states for `uc15-dev-*`. Pretty, aligned, monospace table. Extended in Phase 2 with ECS.

### 1.13 Verify the event path on real AWS
Capture each step's output to evidence (see Acceptance criteria). Use throwaway objects under `uploads/phase1-check/…` and delete them afterwards.

### 1.14 Architecture diagram draft (v0)
`docs/architecture.svg` (hand-authored SVG or diagrams-as-code exported to SVG) showing what exists after Phase 1 **and** what is planned, in the UI's visual language (`04-ui-spec.md` §1): region boundary, VPC, **two AZs**, public and private subnets per AZ, gateway endpoints, worker SG, the data flow S3 → SQS → (ECS, planned) → S3/DynamoDB, DLQ, KMS key usage, Parameter Store. Updated at every phase gate; final in Phase 5. Check it against `07-well-architected.md` so every pillar claim has something visible on the diagram.

---

## Acceptance criteria (run `/verify-phase 1`)

| # | Criterion | How to verify |
|---|---|---|
| 1 | No drift after apply | `terraform -chdir=infra/envs/dev plan -detailed-exitcode` → exit 0 |
| 2 | Static checks clean | `make lint` (fmt, validate, tflint, checkov, ruff) and `make test` pass |
| 3 | Account lock works | `terraform -chdir=infra/envs/dev plan -var expected_account_id=000000000000` fails with the provider's account error (save output) |
| 4 | S3 test event observed | Immediately after creating the notification: `aws sqs receive-message --queue-url <live> --wait-time-seconds 20` shows `"Event":"s3:TestEvent"` (then delete it) |
| 5 | Upload produces exactly one well-formed event | `aws s3 cp tests/fixtures/sample.jpg s3://<originals>/uploads/<uuid>/original.jpg` → receive shows `ObjectCreated:Put`, the key, `size`, `versionId` |
| 6 | Prefix filter works | Upload to `other/x.jpg` → receive with 20 s wait returns nothing |
| 7 | URL-encoding understood | Upload `uploads/phase1-check/a b+c.jpg` → event key is `a+b%2Bc.jpg`; `python -c "from urllib.parse import unquote_plus;print(unquote_plus('…'))"` restores it (evidence for the worker's decoding) |
| 8 | DLQ wiring and alarm | Send a test message to live; receive it 3× without deleting (set visibility 0 each time); 4th receive returns nothing and it appears in `live-dlq`; `live-dlq-not-empty` goes to `ALARM`; the alert email arrives. Then receive+delete it from the DLQ |
| 9 | Retention ordering | `get-queue-attributes` shows live 345600 s, DLQ 1209600 s, `maxReceiveCount` 3 |
| 10 | Bucket hardening | For each bucket: `get-public-access-block` (all true), `get-bucket-encryption`, policy contains the `aws:SecureTransport` deny; originals versioning `Enabled` |
| 11 | Queue policy is confused-deputy safe | Policy JSON shows `aws:SourceArn` and `aws:SourceAccount` conditions |
| 12 | Table shape | `describe-table`: PAY_PER_REQUEST, stream enabled, GSI `by_run`; `describe-time-to-live` enabled on `expires_at`; `describe-continuous-backups` PITR enabled |
| 13 | Cost guard | `aws budgets describe-budgets` shows the budget; SNS subscription status is confirmed (not `PendingConfirmation`) |
| 14 | CI identity ready | `aws iam get-open-id-connect-provider`; the three roles' trust policies show the exact `sub` values |
| 15 | Status tool | `make status` prints all four queues and alarm states |
| 16 | KMS in place | `aws kms describe-key` (customer-managed, enabled) and `get-key-rotation-status` → `true`; `get-bucket-encryption` on originals shows `aws:kms` with the key ARN and `BucketKeyEnabled: true`; `describe-table` shows `SSEDescription.SSEType = KMS` with the key ARN |
| 17 | Parameter Store hierarchy | `aws ssm get-parameters-by-path --path /uc15/dev/ --recursive` lists the worker parameters created so far; `aws ssm describe-parameters --parameter-filters Key=Name,Values=/uc15/dev/secure/alert-email` shows `Type: SecureString` and `KeyId` = the project key (value never printed) |
| 18 | No secrets in Git | `gitleaks detect --source . --redact` → no leaks; the pre-commit hook is installed |
| 19 | Network spans two AZs | `describe-subnets` shows 2 public + 2 private subnets in two different AZs; flow logs active (`describe-flow-logs`) |
| 20 | Parity-ready | `terraform -chdir=infra/envs/staging validate` and `plan` succeed (not applied); the only differences from dev are variable values |
| 21 | Version control hygiene | `git log --oneline --graph` shows one branch/PR per task with Conventional Commit messages; tag `v0.1.0` at the gate |
| 22 | Diagram v0 | `docs/architecture.svg` shows region, VPC, two AZs, public/private subnets, endpoints and the event path |

Evidence → `docs/evidence/phase-1/`, summary → `SUMMARY.md`, tick the gate in `PROGRESS.md`.

## Pitfalls
- Notification before queue policy → "Unable to validate destination configurations". Use `depends_on`.
- The S3 test event arrives once; if your first receive misses it you can re-trigger it by re-applying the notification (or just record that it was consumed by the DLQ test — but criterion 4 wants it seen).
- Budgets: notifications need an email subscriber in the budget itself (separate from SNS) or an SNS topic with a policy allowing `budgets.amazonaws.com` to publish. Pick one and document it.
- `force_destroy` on buckets is fine in dev; **never** on the state bucket.
- Do not create the ECS cluster yet; Container Insights costs start when tasks run, but keep phases clean.
- A KMS key policy that names a role ARN which doesn't exist yet fails to apply. Grow the key policy's role list phase by phase, or use `kms:ViaService` + account-level statements and grant roles through their IAM policies.
- Destroying the stack only *schedules* the KMS key for deletion (7-day window); a recreated stack gets a **new** key, and anything still encrypted with the old one becomes unreadable once the window ends. Fine for dev — but re-encrypt the alert-email SecureString after every rebuild.

## Out of scope in this phase
Worker code, ECS, scaling, API, CloudFront, GuardDuty, UI.

## Hand-off to Phase 2
Outputs needed: originals/thumbnails bucket names, live/backfill queue URLs + ARNs, table name/ARN, ECR repo URLs, subnet IDs (both modes) + SG IDs, SNS topic ARN, KMS key ARN, Parameter Store path prefix.
