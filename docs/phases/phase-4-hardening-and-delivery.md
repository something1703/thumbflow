# Phase 4 — Hardening and delivery

**Goal:** turn the core pipeline into something a stranger could safely use and an expert would respect: a real upload path with limits enforced by S3, CDN delivery, a malware gate with tag-based access control, a backfill lane that cannot slow live traffic, the second scaling mode for comparison, and a chaos template. Each addition is behind clear configuration and keeps the brief-literal path working.

**Brief coverage:** strengthens items 1–4 (the "users upload photos" path, security, scaling comparison); sets up the evidence for Phase 5.

**Rubric coverage:** C2 (networking done properly: private subnets + endpoints), C4 (canary strategy + rollback), C5 (KMS everywhere it matters, TLS checks, malware gate, policy validation), C6 (chaos template).

**Read first:** `01-architecture.md` §3, §4a, §5 (event routing), §7, §10 (`backlog_per_task`), §11–13, §16 · `02-contracts.md` §2–4 (C, D), §6, §9, §12, §13 · ADR-006, 009, 012, 013, 016, 020, 021, 023, 024, 026.

---

## Tasks

### 4.1 Upload API (`services/upload_api`, `modules/upload_api`)
- Lambda (Powertools, Python 3.12, arm64): `POST /v1/uploads` validates `content_type` ∈ allowlist, `0 < size_bytes ≤ MAX_BYTES`, `run_id` regex; generates UUIDv7; `PutItem` ledger `AWAITING_UPLOAD` with `expires_at = now + 24 h` (condition `attribute_not_exists`); returns presigned POST (`02-contracts.md` §9) with the exact conditions from architecture §11. `GET /v1/images/{id}` returns the sanitised item + CDN URLs.
- HTTP API with default-stage throttling; access logs to CloudWatch (JSON format, 14 days).
- Settings from Parameter Store `/uc15/<env>/api/*` (Powertools parameters utility, 60 s cache); role has `kms:GenerateDataKey` on the project key via S3 (default SSE-KMS on originals applies to presigned uploads).
- Terraform pattern for Lambda code ownership mirrors ADR-007: Terraform creates the function from a build artifact on first apply, then `ignore_changes = [filename, source_code_hash]`; `deploy-lambdas.yml` updates code on merge (`make lambdas` builds zips with `uv`, arm64 wheels).
- **Canary deployment (ADR-026)**: alias `live` (the HTTP API integration targets the alias ARN), CodeDeploy application + deployment group (`CodeDeployDefault.LambdaCanary10Percent5Minutes`, auto-rollback on `DEPLOYMENT_FAILURE` and `DEPLOYMENT_STOP_ON_ALARM`, alarms `api-5xx-rate` and `api-lambda-errors` scoped to the alias). In `deploy-lambdas.yml` the API job: update code → `publish-version` → `create-deployment` with an AppSpec (`CurrentVersion` → `TargetVersion` for alias `live`) → wait for success; job summary shows the traffic shift. The backfill and realtime Lambdas use plain `update-function-code` (no live traffic to protect).
- Tests: validation table tests; presigned POST conditions asserted by decoding the policy; `moto` for the ledger write.

### 4.2 Delivery (`modules/delivery`)
- CloudFront distribution and behaviours exactly as architecture §12, OACs for site/thumbnails/runs buckets (bucket policies grant `s3:GetObject` to `cloudfront.amazonaws.com` with `AWS:SourceArn` = distribution ARN).
- CloudFront Function (viewer-request, default behaviour only) for SPA routing.
- S3 CORS on originals: `AllowedMethods=["POST"]`, `AllowedOrigins=["https://<distribution domain>"]`, `AllowedHeaders=["*"]`, `MaxAgeSeconds=3000`.
- `site/config.json` written by Terraform with the contract in `02-contracts.md` §12 (`jsonencode` of real values). Placeholder `index.html` until Phase 5.
- `make smoke` (v2): goes through `https://<cf>/api/v1/uploads`, uploads with the returned POST, polls `/api/v1/images/{id}`, fetches `/t/<id>/v1/md.webp` twice → second response `x-cache: Hit from cloudfront`, `cache-control` contains `immutable`.

### 4.3 Malware gate (`modules/malware_gate`, worker changes)
- Module per architecture §7, `count`-gated by `var.malware_gate`. Copy the GuardDuty plan role policy from the official user guide template.
- Messaging module switches the bucket notification: `eventbridge = true`, no queue block when the gate is on (architecture §5). Add the EventBridge rule → live queue with the queue-policy statement for `events.amazonaws.com`.
- Worker: parse shape C, process only `COMPLETED/NO_THREATS_FOUND`; everything else → claim + `REJECTED` (`MALWARE` or `UNSCANNABLE`) **without calling GetObject**. Set `t_scanned` from the event `time`; emit `ScanLatencyMs`.
- Tests: parser and processor branch tests for every `scanStatus`/`scanResultStatus` combination.
- Real-AWS check: EICAR (generated at runtime, never committed) and a clean image; then turn the gate off and prove the literal S3 → SQS path still works.

### 4.4 Backfill (`modules/backfill`, `services/backfill_enqueue`, `tools/backfill_manifest`)
- Enqueue Lambda for S3 Batch Operations schema 2.0: parse `tasks[0]` (bucket, key, version id), `SendMessage` shape D, respond with `resultCode` per task (`TemporaryFailure` on throttling so Batch Ops retries).
- Batch Operations IAM role (read manifest, invoke Lambda, write report).
- `tools/backfill_manifest`: `ListObjectVersions` under `uploads/` → latest versions only → CSV `bucket,key,versionId` → upload to `runs/batch/manifests/<job>.csv`; `make backfill SPEC=2` creates the job via `aws s3control create-job` (confirmation required: false → job starts immediately; capture job ID).
- Worker: `SPEC_VERSION=2` adds `xl`; claim condition already allows `DONE` with lower spec.
- Small real test: 100 images v1 → backfill to v2 → all `spec_version=2`, `xl` outputs exist, report shows 100 `Succeeded`.

### 4.5 Scaling mode `backlog_per_task` (`modules/worker_service`)
- Implement architecture §10 second mode: target tracking with metric math (`m1/m2`, Container Insights `RunningTaskCount`) + the single-step 0→1 policy. Use `dynamic`/`count` so switching modes cleanly replaces policies and alarms (no orphans).
- Target value variable `backlog_target` (default 120, recomputed from E1).
- Real check: switch to `backlog_per_task`, run 300 images, see 0→1 then proportional scale-out; switch back to `step_visible`; `describe-scaling-policies` and `describe-alarms` show no leftovers.

### 4.6 Chaos (`modules/chaos`)
FIS template + role per architecture §16. Dry run: 200-image upload with ≥ 2 running tasks, start the experiment, service replaces tasks, all `DONE`.

### 4.7 Security review pass
- `aws accessanalyzer validate-policy` for every IAM policy and bucket/queue policy JSON (render from Terraform with `terraform show -json` or `aws iam get-role-policy`) → no errors/security warnings, or each documented.
- checkov/trivy clean; no `*` resources except where required with comments.
- KMS key policy review: only the intended roles, `kms:ViaService` conditions, rotation on; CloudTrail sample of `Decrypt` events attributed to the worker role via S3.
- TLS checks saved as evidence: `curl -I http://<cf-domain>/` → redirect to HTTPS; `curl --tls-max 1.1 https://<cf-domain>/` → handshake fails; an S3 request over plain HTTP → `AccessDenied` (TLS-only policy).
- VPC Flow Logs: one Logs Insights query showing rejected flows (expected: none from workers in private mode).
- Write `docs/security.md`: threat list for untrusted uploads (oversize, decompression bomb, parser exploits, malware, SSRF via SVG — blocked by loader allowlist, path tricks — impossible with generated keys, confused deputy, public exposure) and the control for each with its evidence file.

### 4.8 Private networking mode (required — ADR-023)
- Enable the interface endpoints and endpoint SG built behind `count` in Phase 1 (`ecr.api`, `ecr.dkr`, `logs`, `sqs`, `ssm`, `ecs` — no `ssmmessages`, ECS Exec is off per ADR-031; add `kms` only if task start needs it — test without first), private DNS on.
- Worker SG egress tightened in private mode: 443 to the endpoint SG and to the S3/DynamoDB gateway prefix lists only.
- `private_networking = true` → `make up` → `make deploy` (network config change) → `make smoke`; confirm tasks have **no public IP** and the private route tables have **no** `0.0.0.0/0` route.
- Prove isolation: ECS Exec into a task and show `curl https://example.com` times out while AWS API calls succeed.
- Measure the hourly cost delta (endpoints × AZs) and record it in `08-cost.md`; switch back to `false`, confirm public mode still works, and note the **demo-week switch-on date** in `PROGRESS.md`.

### 4.9 Canary rollback rehearsal (small E7b)
With a steady trickle of API calls (`tools/bulk_put.py --via-api --rate 5`), deploy an API version built with `FAULT_MODE=api_5xx` (returns 500 for every request) through the normal pipeline → CodeDeploy sends 10 % of traffic to it → `api-5xx-rate` alarm → automatic rollback, alias back to the previous version. Record timings and the CodeDeploy deployment ID; the full recorded run is E7b in Phase 5.

---

## Acceptance criteria (run `/verify-phase 4`)

| # | Criterion | How to verify |
|---|---|---|
| 1 | API happy path | `curl` POST `/api/v1/uploads` → 201; multipart POST to S3 → 204; ledger `AWAITING_UPLOAD` → `DONE` |
| 2 | Edge limits | 16 MiB file → S3 rejects (`EntityTooLarge`/policy failure); `image/svg+xml` → API 400; wrong Content-Type in the POST → 403 policy failure; burst with `oha`/`hey` → some `429` |
| 3 | CDN | `/t/...md.webp` second fetch `x-cache: Hit`, `cache-control` immutable; `/timeline` returns `index.html`; `/t/does-not-exist` returns 403/404 (not `index.html`) |
| 4 | Stats caching ready | `/api/v1/*` responses carry correct `Cache-Control` (stats route arrives in Phase 5; verify the behaviour/cache policy now) |
| 5 | Gate on | EICAR → `REJECTED/MALWARE`, worker logs show no download for that key; `aws s3api get-object` on it → `AccessDenied`; clean image → `DONE` with `t_scanned` and `ScanLatencyMs` |
| 6 | Gate off (brief-literal) | Notification config shows the SQS queue configuration again; a direct S3 upload → `DONE` |
| 7 | Backfill | 100/100 `spec_version=2` with `xl`; Batch Ops report all `Succeeded` |
| 8 | Scaling mode switch | Both modes apply cleanly; 0→1 works in `backlog_per_task`; no orphan alarms/policies after switching back |
| 9 | Chaos template | FIS dry run: tasks stopped, service recovered, all images `DONE` |
| 10 | Policies validated | Access Analyzer validation output saved; `docs/security.md` written with evidence links |
| 11 | Drift and checks | `make plan` no drift; CI green on the Phase 4 PRs |
| 12 | Canary configured | `aws lambda get-alias --name live` points to a published version; API integration targets the alias ARN; CodeDeploy deployment group shows `LambdaCanary10Percent5Minutes` with alarm-based rollback |
| 13 | Canary rollback | Rehearsal: CodeDeploy deployment status `Stopped`/`Failed` with rollback, alias back on the previous version, alarm history saved, no 5xx after rollback |
| 14 | Private networking | With the flag on: tasks have no public IP, private route tables have no internet route, endpoints `available` with private DNS, smoke passes, outbound internet from a task fails; with the flag off: public mode smoke passes. Cost delta recorded |
| 15 | Encryption in transit | CloudFront HTTP→HTTPS redirect, TLS < 1.2 refused, S3 non-TLS denied — outputs saved |
| 16 | Diagram updated | `docs/architecture.svg` shows both network modes, endpoints, API + canary path, CloudFront, malware gate |

## Pitfalls
- Presigned POST: `file` must be the last form field; the `Content-Type` field must equal the signed value exactly.
- The Lambda role's session token is embedded in presigned POSTs — keep expiry short (300 s) and do not log the fields.
- GuardDuty plan creation can take a minute to become `ACTIVE`; uploads before that are not scanned (and with the gate on, never reach the queue). Wait for the resource-status event.
- Tag-based deny also blocks you in the console/CLI — expected; document it.
- `aws_s3_bucket_notification` is authoritative: managing EventBridge on/off anywhere else will fight Terraform.
- Batch Operations Lambda responses must echo `invocationSchemaVersion` and each `taskId`; wrong shape fails the whole job.
- Switching scaling modes: target tracking creates its own alarms (named `TargetTracking-…`); make sure step alarms from the other mode are destroyed.

## Out of scope in this phase
Loadgen/recorder/reconcile/report (Phase 5), realtime layer and UI (Phase 5).

## Hand-off to Phase 5
API and CDN base URLs, `config.json` contract live, FIS template ID, backfill tooling, both scaling modes available, gate flag tested both ways, private networking tested both ways with the demo-week switch-on planned, canary pipeline proven. Tag `v0.4.0`.
