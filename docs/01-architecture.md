# 01 — Architecture specification

This is the reference for *what* exists and *how it is configured*. Values here are defaults; if you change one, change it here in the same commit. Message and data formats live in `02-contracts.md`; reasons live in `03-decisions.md`.

## 1. Picture

```mermaid
flowchart LR
  C[Client / loadgen] -->|POST /api/v1/uploads| API[Upload API<br/>HTTP API + Lambda]
  API -->|presigned POST| C
  C -->|multipart POST| S3O[(S3 originals<br/>uploads/)]
  S3O -- gate off: ObjectCreated --> LQ[[SQS live]]
  S3O -- gate on --> GD[GuardDuty<br/>malware scan] -->|scan result event| EB{{EventBridge}} --> LQ
  LQ -. maxReceiveCount 3 .-> LDLQ[[live DLQ]]
  LQ --> WL[ECS service worker-live<br/>Fargate Graviton, Spot+OD]
  BO[S3 Batch Ops + enqueue Lambda] --> BQ[[SQS backfill]] --> WB[ECS service worker-backfill<br/>Fargate Spot]
  BQ -. 3 .-> BDLQ[[backfill DLQ]]
  WL & WB --> S3T[(S3 thumbnails<br/>t/)]
  WL & WB --> DDB[(DynamoDB images)]
  S3T --> CF[CloudFront] --> C
  DDB -- stream --> RT[Realtime Lambdas] -->|WebSocket| UI[Web UI]
  CW[CloudWatch alarms] -->|step scaling| WL
```

## 2. Conventions

| Item | Value |
|---|---|
| Region | `ap-south-1` (variable `region`) |
| Name prefix | `uc15-dev` (`${project}-${env}`) |
| Bucket names | `uc15-dev-<purpose>-<account_id>` |
| Default tags | `Project=uc15`, `Env=dev`, `ManagedBy=terraform`, `Repo=<github repo>` |
| Account guard | provider `allowed_account_ids = [var.expected_account_id]` |
| Log retention | 14 days for every log group |
| Encryption at rest | Customer-managed KMS key `alias/uc15-<env>-data` (rotation on) for the **originals** bucket (with S3 Bucket Key), the **images** table and **SecureString** parameters. SSE-S3 for CloudFront-served buckets (thumbnails, site, runs). SSE-SQS for queues. See §4a and ADR-024. |
| Encryption in transit | TLS everywhere: bucket policies deny non-TLS, CloudFront `redirect-to-https` + HSTS (default certificate, so CloudFront negotiates from TLSv1; TLSv1.2_2021 needs a custom domain — ADR-035), AWS SDK endpoints are HTTPS only, API Gateway HTTPS/WSS only. |
| Environments | `dev` (working) and `staging` (parity proof) — same modules, different `tfvars` (§19, ADR-027). Names use `${project}-${env}`. |

## 3. Network (`modules/network`)

Two placement modes behind one flag, `private_networking` (ADR-023). Both use the same VPC and both span **two Availability Zones**.

| | `private_networking = false` (idle / everyday dev) | `private_networking = true` (**demo week and staging**) |
|---|---|---|
| Subnets used by tasks | 2 public subnets (`10.40.0.0/20` AZ-a, `10.40.16.0/20` AZ-b) | 2 private subnets (`10.40.128.0/20` AZ-a, `10.40.144.0/20` AZ-b), **no route to the internet** |
| Task public IP | yes (`assign_public_ip = true`), no inbound rules | no |
| How tasks reach AWS APIs | public endpoints over TLS + gateway endpoints | VPC endpoints only |
| NAT gateway | none | none |
| Idle cost | ~0 | interface endpoints are billed per endpoint per AZ per hour (≈ US$3–4/day for the set below in two AZs — confirm in `08-cost.md`) |

Always present:
- VPC `10.40.0.0/16`, DNS hostnames + support on, VPC Flow Logs to CloudWatch Logs (reject-only, 14-day retention) for the network-security story.
- **Gateway endpoints** (free) for S3 and DynamoDB on every route table.
- Security group `uc15-<env>-worker`: **no ingress**; egress TCP 443 only (to `0.0.0.0/0` in public mode; to the endpoint SG and the S3/DynamoDB prefix lists in private mode).
- Security group `uc15-<env>-endpoints` (private mode): ingress TCP 443 **only from the worker and loadgen SGs**.

Interface endpoints in private mode (verify the list against the current ECS-on-Fargate "VPC endpoints" documentation before enabling): `ecr.api`, `ecr.dkr`, `logs`, `sqs`, `ssm` (task secrets from Parameter Store), `ecs` (worker calls `DescribeTasks` and task protection), plus `kms` if task-start fails to decrypt SecureString parameters without it. Private DNS enabled on all.

Switching modes is a normal `terraform apply` followed by a worker deploy (the service's network configuration changes); it is rehearsed in Phase 4 and used for the demo.

## 4. Storage (`modules/storage`)

All buckets: Block Public Access (all four), Object Ownership `BucketOwnerEnforced`, bucket policy denying `aws:SecureTransport = false`. `force_destroy = true` in dev/staging **except** the state bucket.

| Bucket | Purpose | Extra config |
|---|---|---|
| `originals` | Raw uploads under `uploads/` | **Default encryption SSE-KMS with the project CMK and S3 Bucket Key enabled** (Bucket Key cuts KMS request cost). Clients send no encryption headers — default encryption applies, so presigned POSTs stay simple; the API role needs `kms:GenerateDataKey` on the key for that to succeed. Versioning **on** (version IDs feed idempotency). Lifecycle: expire noncurrent versions after 7 days; abort incomplete multipart after 1 day; transition current objects to Intelligent-Tiering after 30 days. CORS: allow `POST` from the CloudFront domain (Phase 4). With the gate on: tag-based deny policy (§7). |
| `thumbnails` | Outputs under `t/` | SSE-S3 (served publicly through CloudFront; SSE-KMS would need a key-policy grant to CloudFront for content that is public by design — ADR-024). Versioning off. Objects written with `Cache-Control: public, max-age=31536000, immutable` and correct `Content-Type`. Read only via CloudFront OAC. |
| `site` | Built web UI, `config.json`, `build.json` | Read only via CloudFront OAC. |
| `runs` | Corpus, experiment recordings, Batch Ops manifests/reports | Prefixes `corpus/`, `runs/<run_id>/`, `batch/`. Read of `runs/*` via CloudFront OAC (for replay). |
| `tfstate` (bootstrap) | Terraform state | Versioning on, `prevent_destroy`, no `force_destroy`. |

Separate originals and thumbnails buckets make the S3→SQS recursion loop impossible, and the `uploads/` prefix filter is a second guard (ADR-004).

### 4a. Keys, configuration and secrets (`modules/security`)

- **KMS** customer-managed key `alias/uc15-<env>-data`: symmetric, automatic rotation **on**, deletion window 7 days (dev/staging). Key policy: account root (admin via IAM), plus `kms:Decrypt`/`kms:GenerateDataKey*` usable only **via** S3, DynamoDB and SSM in this region (`kms:ViaService` condition) for the roles that need it (worker task roles, upload API role, GuardDuty plan role, ECS execution role for SecureString). Used by: originals bucket, images table, SecureString parameters.
- **SSM Parameter Store** is the configuration store:
  - `/uc15/<env>/worker/<NAME>` (`String`) — every non-secret worker setting from `02-contracts.md` §7, written by Terraform and injected into the task with the task definition's `secrets` → `valueFrom` (parameter ARN). Changing a value and starting new tasks changes behaviour **without a new image**.
  - `/uc15/<env>/api/<NAME>` (`String`) — upload API settings (read at cold start through the Powertools parameters utility, cached 60 s).
  - `/uc15/<env>/secure/alert-email` (`SecureString`, project CMK) — the only sensitive value in the system (personal data). Created once by the human with the CLI; Terraform reads it via a data source so it never appears in Git or `tfvars`. (It does appear in Terraform state — the state bucket is private, versioned and encrypted.)
- **Secrets Manager is not used** because the system has no credentials to store or rotate: every component authenticates with IAM roles, CI uses OIDC. ADR-025 records this and names Secrets Manager as the place for any future rotatable credential.
- **gitleaks** runs in pre-commit and CI to prove no secret ever enters the repository.

## 5. Messaging (`modules/messaging`)

| Queue | Visibility timeout | Retention | Receive wait | Redrive |
|---|---|---|---|---|
| `uc15-dev-live` | 120 s | 4 days | 20 s (long polling) | → `live-dlq`, `maxReceiveCount = 3` |
| `uc15-dev-live-dlq` | 60 s | **14 days** | 20 s | `redrive_allow_policy` = byQueue [live] |
| `uc15-dev-backfill` | 120 s | 4 days | 20 s | → `backfill-dlq`, 3 |
| `uc15-dev-backfill-dlq` | 60 s | **14 days** | 20 s | byQueue [backfill] |

- SSE-SQS (`sqs_managed_sse_enabled = true`). This works with S3 notifications; the AWS-managed `aws/sqs` KMS key would not (ADR-010).
- DLQ retention is longer than source retention because on standard queues a message keeps its **original enqueue timestamp** when moved to a DLQ; equal retention could expire it almost immediately.
- Live queue policy statements:
  - Allow `s3.amazonaws.com` → `sqs:SendMessage` with `ArnEquals aws:SourceArn = originals bucket ARN` and `StringEquals aws:SourceAccount = account`.
  - (gate on) Allow `events.amazonaws.com` → `sqs:SendMessage` with `ArnEquals aws:SourceArn = <scan-result rule ARN>`.
- Backfill queue policy: allow the backfill enqueue Lambda role only (identity policy is enough; keep the queue policy deny-by-default).

### Event routing

- **Gate off (`malware_gate = false`, the literal brief path):** `aws_s3_bucket_notification` on `originals` with one `queue` block: events `s3:ObjectCreated:*`, `filter_prefix = "uploads/"` → live queue. `depends_on` the queue policy.
- **Gate on:** the same resource sets `eventbridge = true` and has **no** queue block (otherwise workers would race the scan). GuardDuty scans each new object; an EventBridge rule on the default bus matches `source = aws.guardduty`, `detail-type = "GuardDuty Malware Protection Object Scan Result"`, `detail.s3ObjectDetails.bucketName = [originals]` and targets the live queue. **All** scan outcomes go to the queue so the worker records every result in the ledger (clean → process; anything else → `REJECTED` without reading the object).

## 6. Metadata (`modules/metadata`)

- Table `uc15-dev-images`: on-demand, **encrypted with the project CMK**, partition key `image_id` (S), PITR on, deletion protection **off** in dev, TTL attribute `expires_at`, stream `NEW_AND_OLD_IMAGES` (for the realtime layer, Phase 5).
- GSI `by_run`: PK `run_id` (S), SK `created_at` (S), projection ALL. Used by recorder and reconciliation. Run IDs spread writes; do not add a GSI keyed on `status` (hot partition under burst — ADR-011).
- Table `uc15-dev-connections` (created by `modules/realtime` in Phase 5): PK `connection_id`, attribute `topic`, TTL `expires_at`, GSI `by_topic` (PK `topic`).

## 7. Malware gate (`modules/malware_gate`, `count = var.malware_gate ? 1 : 0`)

- `aws_guardduty_malware_protection_plan` on `originals`, `object_prefixes = ["uploads/"]`, tagging `ENABLED`.
- IAM role trusted by `malware-protection-plan.guardduty.amazonaws.com`, permissions **copied from the GuardDuty user guide template** (EventBridge managed rule, bucket notification, GetObject, PutObjectTagging…) **including the template's KMS section**, because the originals bucket uses the project CMK — and the key policy must allow this role to decrypt. Do not hand-write this policy from memory.
- Bucket policy statement (tag-based access control): **Deny** `s3:GetObject` and `s3:GetObjectVersion` on `originals/uploads/*` when `StringNotEquals s3:ExistingObjectTag/GuardDutyMalwareScanStatus = NO_THREATS_FOUND`, **except** `aws:PrincipalArn = <GuardDuty plan role>` (otherwise GuardDuty itself gets `ACCESS_DENIED`). Untagged objects match the negated condition and are denied — intended.
- EventBridge rules: scan result → live queue (above); `GuardDuty Malware Protection Post Scan Action Failed` → SNS alerts.
- Free tier exists for 12 months (scanning, within limits); tagging has a small per-object cost. Keep the flag off except when demonstrating.

## 8. Compute (`modules/compute`)

- ECS cluster `uc15-dev`, Container Insights `enabled` (needed for `RunningTaskCount` in backlog-per-task mode), capacity providers `FARGATE` and `FARGATE_SPOT`.
- ECR repositories `uc15-dev/worker`, `uc15-dev/loadgen`: `IMMUTABLE` tags, basic scan on push, lifecycle keeps the last 20 `sha-*` images and expires untagged after 1 day, `force_delete = true` in dev.

## 9. Worker services (`modules/worker_service`, instantiated twice)

| Setting | `worker-live` | `worker-backfill` |
|---|---|---|
| Queue | live | backfill |
| Task size | 0.5 vCPU / 1 GiB (tune in E4) | 0.5 vCPU / 1 GiB |
| Platform | `ARM64`, `LINUX`, platform version `LATEST` | same |
| Capacity strategy | `FARGATE_SPOT` weight 3, `FARGATE` weight 1, base 0 | `FARGATE_SPOT` weight 1 only |
| min / max tasks | 0 / 10 (raise only after the quota check) | 0 / 4 |
| Scaling | §10 | step on its own queue, max 4 |

Task definition (container `worker`):
- Image `<ecr>/uc15-dev/worker:sha-<gitsha>` (variable `worker_image_tag` for the very first revision; CI owns later revisions).
- `readonlyRootFilesystem = true`; volume `tmp` mounted at `/tmp`; ephemeral storage default (20 GiB).
- `linuxParameters.initProcessEnabled = true`; `stopTimeout = 110` (Fargate max 120).
- Health check `CMD-SHELL python -m thumbnailer.health || exit 1`, interval 30, timeout 5, retries 3, startPeriod 30.
- Logs `awslogs`, group `/uc15/dev/worker-<lane>`, `mode = non-blocking`, `max-buffer-size = 4m`.
- Configuration from `02-contracts.md §7`, injected through the task definition `secrets` block with `valueFrom` = Parameter Store ARNs under `/uc15/<env>/worker/` (§4a). Only `AWS_REGION` and `LANE` are plain `environment` entries.

Service: subnets and public IP per `private_networking` (§3), SG above, `enable_execute_command = false` (ECS Exec needs a writable root filesystem for the SSM agent; read-only root wins, ADR-031), `propagate_tags = SERVICE`, `deployment_minimum_healthy_percent = 100`, `deployment_maximum_percent = 200`, `deployment_circuit_breaker { enable = true, rollback = true }`, `alarms { alarm_names = [worker error-rate alarm], enable = true, rollback = true }` (Phase 3), `lifecycle.ignore_changes = [task_definition, desired_count]`.

IAM:
- **Execution role:** `AmazonECSTaskExecutionRolePolicy` + `ssm:GetParameters` on `/uc15/<env>/worker/*` + `kms:Decrypt` on the project key (via SSM).

**Deployment strategy — rolling** (ADR-026): `minimumHealthyPercent = 100`, `maximumPercent = 200`, circuit breaker with rollback, CloudWatch-alarm rollback. New tasks start alongside old ones; old tasks drain gracefully (SIGTERM → finish in-flight → exit). Blue/green is not used for the workers because a queue consumer receives no traffic to shift: both colours would poll the same queue at once, so "switching" would only be a rolling update with extra cost.
- **Task role (per lane):** `sqs:ReceiveMessage, DeleteMessage, ChangeMessageVisibility, GetQueueAttributes` on its queue; `s3:GetObject, GetObjectVersion, GetObjectTagging` on `originals/uploads/*`; `s3:PutObject` on `thumbnails/t/*`; `dynamodb:GetItem, PutItem, UpdateItem` on the images table; `kms:Decrypt, kms:GenerateDataKey` on the project key with `kms:ViaService` ∈ {s3, dynamodb}; `ecs:UpdateTaskProtection, ecs:GetTaskProtection` and `ecs:DescribeTasks` scoped to the cluster (verify the exact permissions the scale-in protection endpoint requires on the ECS "task scale-in protection" IAM page). Nothing else (no ECS Exec, ADR-031) — no wildcards on resources except where an API requires it, with a comment.

## 10. Autoscaling (`worker_service`, variable `scaling_mode`)

Scalable target: `ecs:service:DesiredCount`, min 0, max per §9.

### Mode `step_visible` (default — the brief's requirement)

- **Scale-out alarm** `uc15-dev-<lane>-visible`: `AWS/SQS ApproximateNumberOfMessagesVisible` (QueueName), statistic `Maximum`, period 60 s, 1 of 1 datapoints, `GreaterThanThreshold 0`, `treat_missing_data = notBreaching`.
- **Scale-out policy** (StepScaling, `ChangeInCapacity`, cooldown 60 s, aggregation `Maximum`), steps relative to threshold 0:
  `[0, 50) → +1`, `[50, 200) → +2`, `[200, 1000) → +4`, `[1000, ∞) → +8`.
- **Scale-in alarm** `uc15-dev-<lane>-drained`: metric math `visible + notVisible + FILL(sent, 0)` (gauges `Maximum`, `NumberOfMessagesSent` `Sum`, 60 s; ADR-034), `LessThanOrEqualToThreshold 0` for **3 of 3** periods, `treat_missing_data = notBreaching`.
- **Scale-in policy** (StepScaling, `ExactCapacity`, one step with upper bound 0 → capacity 0).
- Why scale-in watches `notVisible` too: messages in flight are being processed; scaling in on `visible = 0` alone would target busy tasks. Task scale-in protection is the second line of defence.
- Known flaw we demonstrate in E3: the absolute metric ignores current capacity, so under steady load the scale-out alarm keeps adding tasks every cooldown even when existing tasks keep up.

### Mode `backlog_per_task` (comparison, Phase 4)

- Target tracking with a customized metric using metric math: `m1 = AWS/SQS ApproximateNumberOfMessagesVisible (Average, 60 s)`, `m2 = ECS/ContainerInsights RunningTaskCount (ClusterName, ServiceName, Average, 60 s)`, `e1 = m1 / m2`, target = `acceptable_latency_s / avg_processing_s` (start with 60 / 0.5 = 120; recompute from E1 data).
- Target tracking scales proportionally to current capacity, so it **cannot leave zero** (and `m2 = 0` makes the expression invalid). Keep the step scale-out alarm in this mode too, with a single step `[0, ∞) → ExactCapacity 1`, to handle 0 → 1. When several policies fire, Application Auto Scaling uses the one giving the largest capacity.

## 11. Upload API (`modules/upload_api`, Phase 4)

- API Gateway **HTTP API** `uc15-dev-api`, routes `POST /v1/uploads`, `GET /v1/images/{id}`, `GET /v1/stats` (Phase 5), default stage throttling burst 50 / rate 25.
- Lambda `uc15-dev-upload-api` (Python 3.12, arm64, 256 MB, 10 s), alias `live`. Permissions: `s3:PutObject` on `originals/uploads/*` (presigned POST is signed with this role), `kms:GenerateDataKey` on the project key via S3, `dynamodb:PutItem, GetItem` on images, `ssm:GetParametersByPath` on `/uc15/<env>/api/`.
- CodeDeploy application `uc15-dev-api` (compute platform `Lambda`) and deployment group with the canary config and alarm-based auto-rollback (see below).
- Presigned POST conditions: exact key, `content-length-range 1..15728640` (15 MiB), exact `Content-Type` from the allowlist, `x-amz-meta-run-id`, expiry 300 s. Writes ledger item `AWAITING_UPLOAD` with TTL 24 h.
- Exposed through CloudFront at `/api/*` (same origin as the UI, no CORS for the API). S3 CORS on `originals` allows `POST` from the CloudFront domain for the direct upload.
- **Deployment strategy — canary** (ADR-026): the HTTP API integration targets the Lambda alias `live`, never `$LATEST`. A deploy publishes a new version and AWS **CodeDeploy** shifts the alias with `CodeDeployDefault.LambdaCanary10Percent5Minutes` (10 % of requests for 5 minutes, then 100 %). The deployment group watches two alarms on the alias — `api-5xx-rate` (API Gateway 5xx > 2 % over 1 min) and `api-lambda-errors` (alias `Errors` > 0 for 2 of 2 min) — and **rolls back automatically** if either fires. Settings are read from Parameter Store `/uc15/<env>/api/*`.

## 12. Delivery (`modules/delivery`, Phase 4)

One CloudFront distribution, `PriceClass_200`, HTTP/2+3, TLS default certificate (no custom domain needed).

| Path | Origin | Cache policy |
|---|---|---|
| `/t/*` | thumbnails bucket (OAC) | `CachingOptimized` (objects are immutable) |
| `/runs/*` | runs bucket (OAC) | `CachingOptimized` |
| `/api/*` | HTTP API | `UseOriginCacheControlHeaders` + origin request policy `AllViewerExceptHostHeader`. `/v1/stats` returns `Cache-Control: max-age=2` so many viewers collapse to ~1 origin call per edge every 2 s. Everything else `no-store`. |
| default | site bucket (OAC) | `CachingOptimized`; CloudFront Function on viewer-request rewrites non-file paths to `/index.html` (SPA routing). Do **not** use custom error responses for this — they would mask real 403/404s on `/t/*`. |

## 13. Backfill (`modules/backfill`, Phase 4)

- Lambda `uc15-dev-backfill-enqueue` invoked by **S3 Batch Operations** (invocation schema 2.0) → `SendMessage` to the backfill queue per object → returns `Succeeded` / `TemporaryFailure` / `PermanentFailure` per task.
- IAM role for Batch Operations: read manifest, invoke Lambda, write the completion report to `runs/batch/reports/`.
- Manifest: CSV `bucket,key,versionId` produced by `tools/backfill_manifest` (S3 Inventory's first report can take up to 48 h — do not depend on it for the demo).
- Worker spec version bump (`SPEC_VERSION=2`) adds a variant; backfill regenerates outputs under `t/<id>/v2/`.

## 14. Realtime (`modules/realtime`, Phase 5)

- API Gateway **WebSocket API**: `$connect` (query `topic=firehose` or `topic=image:<id>`), `$disconnect`. Connections table above.
- `broadcast` Lambda: event source = images table stream, batch size 100, batching window 1 s; sends per-image events to `image:<id>` subscribers and one compact batch per invocation to `firehose`; deletes connections on `GoneException`.
- `events_relay` Lambda: EventBridge rules for `ECS Task State Change` (cluster `uc15-dev`), `ECS Service Action`, and `CloudWatch Alarm State Change` (alarms prefixed `uc15-dev-`) → firehose.
- `stats` Lambda behind `GET /api/v1/stats`: `GetQueueAttributes` for 4 queues + `DescribeServices` for 2 services; in-memory cache 1 s; response `Cache-Control: max-age=2`.

## 15. Observability (`modules/observability`)

- SNS topic `uc15-dev-alerts` with an email subscription (`alert_email` variable; human confirms the email).
- AWS Budgets monthly cost budget (`monthly_budget_usd`, default 25) with notifications at 50/80/100 % actual and 100 % forecast.
- Alarms (all → SNS): `live-dlq-not-empty`, `backfill-dlq-not-empty` (visible > 0), `live-oldest-age` (`ApproximateAgeOfOldestMessage` > 300 s for 5 min), `worker-error-rate` (EMF `Processed{Outcome=Error}` / total > 20 % over 2 periods — also used for deploy rollback), `slo-latency` (p95 `EndToEndMs` > `slo_p95_ms` for 5 min), `gd-post-scan-failed` (gate on), `api-5xx-rate` and `api-lambda-errors` (canary rollback, §11), `task-replaced` (EventBridge rule on ECS task stops with `stopCode` other than scale-in/deployment → SNS, so auto-healing is visible as a notification).
- Dashboard `uc15-dev-pipeline` (JSON from `templatefile`): queue depth (visible / not visible / DLQ) per lane, oldest message age, desired vs running tasks, throughput by outcome, `EndToEndMs` p50/p95/p99, `ProcessingMs` p95, bytes in/out, alarm states.

## 16. Chaos (`modules/chaos`, Phase 4)

- `aws_fis_experiment_template` `uc15-dev-stop-half-workers`: action `aws:ecs:stop-task`, targets `aws:ecs:task` for cluster `uc15-dev` service `uc15-dev-worker-live`, selection `PERCENT(50)`; stop condition = `live-oldest-age` alarm. IAM role for FIS limited to that cluster.
- Worker test hook (`CHAOS_HOOKS=on` in dev only): objects with metadata `x-amz-meta-chaos: crash` make the worker raise an unhandled exception after claiming, to exercise the DLQ path; `x-amz-meta-chaos: hang` blocks the main loop so the health check fails and ECS replaces the task (auto-healing). Off by default; the deploy pipeline refuses `CHAOS_HOOKS=on` outside experiment runs.

## 17. CI identity (`infra/bootstrap`)

- S3 state bucket (§4) — state uses `use_lockfile = true`, no DynamoDB lock table needed.
- IAM OIDC provider for `token.actions.githubusercontent.com`, audience `sts.amazonaws.com`.
- Roles:
  - `uc15-gha-plan` — `sub` ∈ {`repo:OWNER/REPO:pull_request`, `repo:OWNER/REPO:ref:refs/heads/main`} (PR plans, and the plan step of `infra.yml` before the approved apply, ADR-033); `ReadOnlyAccess` + read/write on the state bucket prefix (lock file, saved plan files).
  - `uc15-gha-deploy` — `sub` = `repo:OWNER/REPO:ref:refs/heads/main`; ECR push to project repos, `ecs:RegisterTaskDefinition`, `DescribeTaskDefinition`, `UpdateService`, `DescribeServices` on project resources, `iam:PassRole` on the worker task/execution roles only, `lambda:UpdateFunctionCode` on project functions, `s3:PutObject` on `site`, `cloudfront:CreateInvalidation` on the distribution, `ssm:GetParameter` on `/uc15/<env>/ci/outputs` (names-only view of the environment) and `/uc15/<env>/worker/CHAOS_HOOKS` (deploy guard) — never the Terraform state (ADR-033).
  - `uc15-gha-apply` — `sub` ∈ {`repo:OWNER/REPO:environment:dev`, `repo:OWNER/REPO:environment:staging`}; broad permissions for Terraform apply, usable only from the protected GitHub environments (required reviewer).
  - Deploy permissions are scoped with `uc15-*` name patterns so they cover both environments; the deploy role additionally gets `lambda:PublishVersion`, `lambda:GetAlias`, and `codedeploy:CreateDeployment / GetDeployment / GetDeploymentConfig / RegisterApplicationRevision` on the project's CodeDeploy application.
- GitHub repository settings (variables, environments with reviewers, branch protection) are applied by `tools/github_setup.sh` using `gh api` — no clicking — so the CI setup is also code.

## 18. Cost shape (guidance, verify on the pricing pages)

Idle cost is near zero with `private_networking = false`: no NAT, no load balancer, services at 0 tasks, on-demand DynamoDB, pay-per-request APIs; the KMS key is a small fixed monthly charge. Costs appear during load tests (Fargate task-seconds, Container Insights metrics, CloudWatch metrics/logs, GuardDuty scans beyond free tier) and while private networking is on (interface endpoints). The budget alarm is the guard; `make status` must show 0 running tasks when idle. The full estimate (AWS Pricing Calculator) lives in `08-cost.md`.

## 19. Environments and parity

| | `dev` | `staging` |
|---|---|---|
| Root module | `infra/envs/dev` | `infra/envs/staging` |
| Modules | `infra/envs/dev/main.tf` calls `module "stack" { source = "../../stack" … }` | the identical call from `infra/envs/staging/main.tf` |
| State | `uc15/dev/terraform.tfstate` | `uc15/staging/terraform.tfstate` (same bucket, separate keys and lock files) |
| VPC CIDR | `10.40.0.0/16` | `10.41.0.0/16` |
| `max_tasks` live / backfill | 10 / 4 | 4 / 2 |
| `private_networking` | false (true in demo week) | **true** |
| `malware_gate` | toggled for experiments | true |
| GitHub environment | `dev` | `staging` |
| Lifetime | the whole project | applied to prove parity (Phase 3), smoke-tested, then destroyed to save cost; recreated on demand |

Only `tfvars` differ. CI plans both environments on every PR touching `infra/**`; any difference other than variable values is a bug.

## 20. High availability and failure domains

- **Workers** run in two AZs (two subnets); ECS spreads service tasks across AZs by default. Losing one AZ halves capacity; autoscaling replaces it in the other.
- **S3, SQS, DynamoDB, EventBridge, Lambda, API Gateway** are regional services replicated across multiple AZs by AWS. **CloudFront** is global.
- **No single-AZ component** exists in the data path (no NAT gateway, no single instance).
- **Durability of work**: a message is deleted only after outputs and the ledger update succeed; any crash returns it to the queue (visibility timeout) and repeated failure lands it in the DLQ (14-day retention).
- **Recovery**: originals are versioned (7-day noncurrent retention), the table has PITR (35 days), everything else is rebuilt from Terraform. Single-region is a deliberate scope decision (no cross-region requirement); RPO/RTO statements are in `07-well-architected.md`.
