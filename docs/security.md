# Security

Rubric criterion 5 (Security and DevSecOps). This file states what protects the system, where each control is configured, and which evidence file proves it. Everything described here is read from the Terraform in `infra/` and the code in `services/`; where evidence has not been captured yet the row says so instead of claiming it.

Companion documents: `01-architecture.md` §3, §4a, §7, §9, §17 (configuration), `03-decisions.md` ADR-009, 012, 015, 023, 024, 025, 030, 031, 033, 035, 036 (reasons), `07-well-architected.md` §2 (pillar mapping).

## 1. What is protected, and from whom

| Asset | Threat actor | Main controls |
|---|---|---|
| The AWS account and its credentials | Leaked or over-broad credentials | No IAM users or access keys for the project; GitHub OIDC with role trust pinned to an exact `sub`; gitleaks in pre-commit and CI; account lock in the provider |
| Uploaded originals (personal data) | Anonymous internet, compromised worker | Presigned POST limits, SSE-KMS with a customer-managed key, Block Public Access, TLS-only bucket policy, optional malware gate with tag-based read deny |
| Worker runtime | Hostile image file | Magic-byte allowlist, pixel limit before decode, libvips untrusted loaders blocked, non-root read-only container, task role limited to its own queue, prefixes and table |
| Public endpoints (upload API, WebSocket, stats) | Abuse, scraping, flooding | Stage throttling, size and type limits enforced by S3 itself, 24 h TTL on unclaimed ledger items, read-only public data |
| Delivery pipeline | Malicious change, stolen CI token | Protected `main`, required `ci-ok`, apply only from GitHub environments with a required reviewer, three narrow roles, saved plan applied exactly as approved |

## 2. Identity and access management

No role is shared between components, and no policy is attached to a human or to a user. Trust policies on service roles carry `aws:SourceAccount` (and `aws:SourceArn` where the service supports it) to stop confused-deputy use.

### 2.1 Runtime roles (created by `infra/modules/*`)

| Role | Trusted by | Allowed (resource scope) | Source |
|---|---|---|---|
| Worker task role, one per lane (`uc15-<env>-worker-<lane>-task`) | `ecs-tasks.amazonaws.com`, account and ECS ARN conditions | `sqs:ReceiveMessage`, `DeleteMessage`, `ChangeMessageVisibility`, `GetQueueAttributes` on **its own queue**; `s3:GetObject`, `GetObjectVersion`, `GetObjectTagging` on `originals/uploads/*`; `s3:PutObject` on `thumbnails/t/*`; `dynamodb:GetItem`, `PutItem`, `UpdateItem` on the images table; `kms:Decrypt`, `GenerateDataKey` on the project key with `kms:ViaService` limited to S3 and DynamoDB; `ecs:GetTaskProtection`, `UpdateTaskProtection`, `DescribeTasks` on tasks of the project cluster | `modules/worker_service/iam.tf`; rendered policy in `docs/evidence/phase-2/11-least-privilege.txt` |
| Worker execution role | `ecs-tasks.amazonaws.com` | `AmazonECSTaskExecutionRolePolicy` (image pull, log write); `ssm:GetParameters` on `/uc15/<env>/worker/*`; `kms:Decrypt` on the project key via SSM only | same file |
| Upload API Lambda role | `lambda.amazonaws.com`, account condition | `dynamodb:PutItem`, `GetItem` on the images table; `s3:PutObject` on `originals/uploads/*` (needed to sign the presigned POST); `kms:GenerateDataKey`, `Decrypt` via S3 and DynamoDB; SSM read of `/uc15/<env>/api/*`; own log group; X-Ray write (the one `*` resource, because X-Ray has no resource-level permissions) | `modules/upload_api/main.tf` |
| CodeDeploy service role | `codedeploy.amazonaws.com`, account condition | AWS-managed `AWSCodeDeployRoleForLambda` (alias update, alarm describe) | `modules/upload_api/codedeploy.tf` |
| Realtime roles, one per function (`ws_connect`, `ws_disconnect`, `broadcast`, `events_relay`, `stats`) | `lambda.amazonaws.com`, account condition | Per function and nothing more: `PutItem` or `DeleteItem` on the connections table; `Query` on the `by_topic` index and `execute-api:ManageConnections` on **this** WebSocket API (fan-out functions); `dynamodb:DescribeStream`, `GetRecords`, `GetShardIterator`, `ListStreams` on the images stream (`broadcast` only); `sqs:GetQueueAttributes` on the four queues and `ecs:DescribeServices` on the two worker services (`stats` only); key use via DynamoDB only | `modules/realtime/iam.tf` |
| Backfill enqueue Lambda role | `lambda.amazonaws.com`, account condition | `sqs:SendMessage` to the backfill queue; own logs; X-Ray write | `modules/backfill/main.tf` |
| S3 Batch Operations role | `batchoperations.s3.amazonaws.com` | Read the manifest prefix, invoke the enqueue function, write completion reports under `batch/reports/` | `modules/backfill/main.tf` |
| GuardDuty malware protection plan role (gate on) | `malware-protection-plan.guardduty.amazonaws.com` | The permissions of the GuardDuty user-guide template (same Sids and actions, nothing added): managed EventBridge rule, object tagging, bucket notification, `GetObject`, plus the template's KMS section for the project key via S3 | `modules/malware_gate/main.tf` |
| FIS experiment role (`chaos_hooks`) | `fis.amazonaws.com`, account and experiment ARN conditions | `ecs:StopTask`, `DescribeTasks` on tasks of the project cluster (condition `ecs:cluster`); `ecs:ListTasks` pinned to the cluster by condition; `tag:GetResources`; log-delivery actions (no resource-level support) | `modules/chaos/main.tf` |
| Loadgen execution and task roles | `ecs-tasks.amazonaws.com` | Execution: ECR pull for its repository, own logs. Task: `s3:GetObject` on `runs/corpus/*`, `GetObject`/`PutObject` on the `runs/*` keys of the runs bucket (its own client logs), list restricted by prefix condition. **No access to the originals bucket**: uploads go through presigned POSTs | `modules/loadgen/main.tf` |

Worker tasks have no ECS Exec and no `ssmmessages:*` permissions (ADR-031).

### 2.2 CI roles (created by `infra/bootstrap`, applied once by a human)

| Role | Trust (`sub` claim, `aud = sts.amazonaws.com`) | Permissions |
|---|---|---|
| `uc15-gha-plan` | pull requests of this repository and `refs/heads/main` | AWS-managed `ReadOnlyAccess`, plus read/write of the state prefix `uc15/*` (lock file, saved plans) and `kms:Decrypt` through SSM for project parameters only |
| `uc15-gha-deploy` | `refs/heads/main` only | ECR push to `uc15-*` repositories; `ecs:RegisterTaskDefinition`, `DescribeTaskDefinition`, `TagResource` (no resource-level support); `UpdateService`, `DescribeServices` on project services; `iam:PassRole` on the worker roles, only to `ecs-tasks.amazonaws.com`; Lambda `UpdateFunctionCode`, `PublishVersion`, `GetAlias` on project functions; CodeDeploy deployment actions on project applications; site bucket sync; CloudFront invalidation on distributions tagged `Project=uc15`; `ssm:GetParameter` on `/uc15/<env>/ci/outputs` and `/uc15/<env>/worker/CHAOS_HOOKS` only. **No access to Terraform state** (ADR-033) |
| `uc15-gha-apply` | `environment:dev` and `environment:staging` only (jobs behind a required reviewer) | AWS-managed `PowerUserAccess`, plus IAM limited to `uc15-<env>-*` roles and policies. Explicit denies: any IAM change to `uc15-gha-*` roles and to the OIDC provider, deleting or re-policying the state bucket, and every action outside the home region except global services |

Trust policies use the repository's immutable OIDC subject (`repo:OWNER@ID/REPO@ID:...`) when GitHub reports one, so a deleted and re-created repository with the same name cannot assume the roles (runbook §7, bootstrap variable `github_oidc_sub_prefix`). The account's single GitHub OIDC provider belongs to another project and is referenced read-only (ADR-030); isolation comes from our role trust policies, not from the provider.

Evidence: `docs/evidence/phase-1/14-ci-identity.txt` (trust policies as deployed), `docs/evidence/phase-3/11-github-setup.txt` (variables only, reviewer on both environments, `main` protected with `ci-ok`).

## 3. Encryption

### 3.1 At rest (ADR-024)

| Data | Mechanism |
|---|---|
| Originals bucket | SSE-KMS with the project CMK `alias/uc15-<env>-data`, S3 Bucket Key on; SSE-C blocked by the bucket's default encryption setting |
| Images table, connections table | DynamoDB encryption with the same CMK; point-in-time recovery on both |
| `SecureString` parameters (alert email) | The same CMK |
| CloudWatch log groups, SNS alerts topic, flow logs | The same CMK where the key policy allows the service (log groups of the project, CloudWatch/Budgets/EventBridge publishers for the topic) |
| Thumbnails, site, runs buckets | SSE-S3: content is public by design and served by CloudFront; a CMK would need a CloudFront key grant for no confidentiality gain |
| Queues | SSE-SQS; the AWS-managed `aws/sqs` key would break S3 event delivery (ADR-010, ADR-024) |
| Terraform state | State bucket: versioned, SSE-KMS with the AWS-managed `aws/s3` key (a CMK here would have to outlive every environment stack), TLS-only policy |

**Key policy** (`modules/security/main.tf`): the account root delegates to IAM; project roles (worker task and execution roles, upload API role, realtime roles, GuardDuty plan role) may use `Decrypt` and `GenerateDataKey*` **only** with `kms:ViaService` in the S3, DynamoDB, SSM, SNS or SQS endpoints of this region; CloudWatch Logs may use it only for log groups under `/uc15/<env>/`; CloudWatch, Budgets and EventBridge may publish to the encrypted alerts topic within this account. Automatic rotation is on; the deletion window is 7 days in dev and staging.

Evidence: `docs/evidence/phase-1/16-kms.txt` (customer-managed, enabled, rotation true, bucket default), `docs/evidence/phase-1/10-bucket-hardening.txt`, `docs/evidence/phase-2/14-kms-decrypt-cloudtrail.json` (CloudTrail `Decrypt` events attributed to the worker role, invoked by DynamoDB).

### 3.2 In transit

| Path | Control | Status |
|---|---|---|
| Every S3 bucket | Bucket policy `DenyInsecureTransport` (`aws:SecureTransport = false`) | Applied; evidence in `docs/evidence/phase-1/10-bucket-hardening.txt` |
| AWS SDK calls from workers, Lambdas and tools | HTTPS endpoints only; worker SG egress is TCP 443 only | Applied |
| HTTP API and WebSocket API | HTTPS and WSS only (API Gateway default) | Applied |
| CloudFront (viewer side) | `redirect-to-https`, HSTS response header, `https-only` to the API origin | Behind `cdn_distribution` (ADR-035), see §8 |
| CloudFront viewer TLS floor | With the default `*.cloudfront.net` certificate AWS fixes the policy at `TLSv1`; `TLSv1.2_2021` needs a custom domain and ACM certificate, out of scope | Known gap, checkov skip with reason (§7) |
| Explicit TLS checks (CloudFront redirect, TLS below 1.2 refused by S3 and API Gateway, plain-HTTP S3 request denied) | Phase 4 task 4.7 | <!-- 4.7 TLS evidence: add file links when captured --> |

## 4. Network

- Workers run in two Availability Zones. Security group `uc15-<env>-worker`: **no ingress rules**, egress TCP 443 only (to `0.0.0.0/0` in public mode; to the endpoint security group and the S3/DynamoDB prefix lists in private mode).
- `private_networking = true` places tasks in private subnets with no internet route and reaches AWS APIs through VPC endpoints (`ecr.api`, `ecr.dkr`, `logs`, `sqs`, `ssm`, `ecs`, plus the S3 and DynamoDB gateway endpoints). The endpoint security group accepts 443 only from the worker security group (ADR-023). Staging always runs this mode; dev switches it on for the demo week because interface endpoints bill hourly.
- No NAT gateway, no EC2, no RDS anywhere. Lambdas are not in the VPC (checkov skips, §7).
- VPC Flow Logs record rejected flows to a KMS-encrypted log group, 14-day retention (`docs/evidence/phase-1/19-network.txt`).

## 5. Untrusted uploads

| Threat | Control | Where | Evidence |
|---|---|---|---|
| Oversized or empty file | Presigned POST condition `content-length-range 1..15728640`; S3 refuses the upload itself; API also checks `size_bytes` | `services/upload_api/src/upload_api/presign.py`, `validation.py` | Phase 4 criterion 2 <!-- 4.1 edge-limits evidence --> |
| Wrong or spoofed type (for example SVG) | API allowlist `image/jpeg`, `image/png`, `image/webp`; the exact `Content-Type` is a POST policy condition; the worker then trusts magic bytes, not the declared type | same; `services/worker` parser | worker unit tests; Phase 4 criterion 2 |
| Key tricks, path traversal | Keys are generated by the API (`uploads/{image_id}/original.{ext}`), never built from user text; the filename is informational and never reaches a key. The POST policy pins the exact key | `validation.py`, contracts §2 | upload API unit tests |
| Replay or reuse of a presigned POST | Expiry 300 s, exact key; the ledger item is created with `attribute_not_exists(image_id)`; the policy embeds the Lambda role's session token, so fields are never logged | `presign.py` | upload API unit tests |
| Unclaimed upload reservations filling the table | `AWAITING_UPLOAD` items expire by TTL after 24 h; stage throttling 25 rps with burst 50 | `modules/upload_api` | `GET /v1/images/{id}` behaviour in service tests |
| Decompression bomb | Header-only probe and `MAX_PIXELS = 50,000,000` check before decode; `MAX_BYTES` streaming cap on download | `services/worker` engine and I/O | `docs/evidence/phase-2/12a-bad-inputs.json` (a 20000x20000 PNG is rejected as `TOO_MANY_PIXELS`) |
| Parser exploits, SSRF through SVG or other loaders | libvips with `VIPS_BLOCK_UNTRUSTED=1` (untrusted loaders disabled); formats limited to JPEG, PNG, WebP; non-root, read-only root filesystem, `/tmp` the only writable path | worker Dockerfile and config | `docs/evidence/phase-2/12a-bad-inputs.json`, `docs/evidence/phase-2/02-image.txt` (arm64 manifest, UID 10001, libvips 8.18.8) |
| Location leakage | EXIF, GPS and XMP are stripped from every output (`had_gps` recorded on the ledger) | worker engine | smoke test and E1 spot check; `docs/evidence/phase-2/11-smoke.json` |
| Malware | GuardDuty Malware Protection for S3 (flag `malware_gate`), see §6 | `modules/malware_gate` | `docs/evidence/phase-4/gate-eicar.txt` |
| Duplicate or replayed events | Idempotent ledger (conditional claim with lease, deterministic output keys) | ADR-003 | `docs/evidence/phase-2/12b-duplicate.json`, `05-duplicate-metric.txt` |
| S3 to SQS recursion or event forgery | Separate buckets, `uploads/` prefix filter; queue policy allows `s3.amazonaws.com` only with `aws:SourceArn` = originals bucket and `aws:SourceAccount` = this account | `modules/messaging` | `docs/evidence/phase-1/11-queue-policy.json`, `06-prefix-filter.txt` |
| Public exposure of a bucket | Block Public Access (all four settings), `BucketOwnerEnforced`, no public bucket policy; CloudFront reads through OAC with `AWS:SourceArn` = the distribution | `modules/storage` | `docs/evidence/phase-1/10-bucket-hardening.txt` |
| Worker confusion on poison or hostile input | Bad inputs become `REJECTED` with a reason code; unexplained failures go to the DLQ after 3 receives (14 days) with an alarm | worker, `modules/messaging` | `docs/evidence/phase-2/12c-dlq.json`, `12c-dlq-timeline.txt` |

## 6. Malware gate (ADR-009)

With `malware_gate = true`:

1. The bucket notification has `eventbridge = true` and **no** queue target, so workers cannot race the scan.
2. GuardDuty scans each new object under `uploads/` and tags it `GuardDutyMalwareScanStatus`.
3. An EventBridge rule sends **every** scan result for the bucket to the live queue; the worker processes only `COMPLETED` with `NO_THREATS_FOUND` and records everything else as `REJECTED` (`MALWARE` or `UNSCANNABLE`) **without calling `GetObject`**.
4. A bucket policy denies `s3:GetObject` and `s3:GetObjectVersion` on `uploads/*` unless the object tag equals `NO_THREATS_FOUND`, exempting only the GuardDuty plan role by `aws:PrincipalArn`. Untagged objects are denied too (fail closed), so even a compromised worker or an administrator cannot read an unscanned or infected object.
5. A second rule sends `GuardDuty Malware Protection Post Scan Action Failed` to the alerts topic.

With the flag off the literal brief path (S3 event to SQS) is active and the tag-based policy is absent.

**E9 evidence, `docs/evidence/phase-4/gate-eicar.txt` (run `p4-eicar-3`, 2026-12-13):** the EICAR test string, generated in memory by the load generator and never stored, was uploaded with the gate on.

- Ledger: `status = REJECTED`, `reason_code = MALWARE`, `reason_detail = scan COMPLETED/THREATS_FOUND`, `scan_result = THREATS_FOUND`, `t_scanned` recorded.
- Object tag: `GuardDutyMalwareScanStatus=THREATS_FOUND`.
- `aws s3api get-object` on that key with the administrator IAM user: `AccessDenied ... with an explicit deny in a resource-based policy`.

Honest note recorded in the same file: runs `p4-eicar-1` and `p4-eicar-2` were uploaded within about 25 seconds of plan creation, before the new notification configuration had propagated. S3 still sent plain `ObjectCreated` events, the worker tried to read the untagged object and the bucket policy refused it. The failure was closed rather than open, and the third run, made after the gate was effective, is the result. The runbook and phase 4 pitfalls say to wait for the plan to become `ACTIVE` before uploading.

The gate's latency cost, gate on versus off (`ScanLatencyMs`, end-to-end p95), is measured in experiment E9: <!-- E9 result -->

## 7. DevSecOps: scans and suppressions

| Check | When | Config |
|---|---|---|
| gitleaks (default rules, no allowlist beyond defaults) | pre-commit hook, and in CI over the full history of the ref (`gitleaks git`, fails on any finding) | `.gitleaks.toml`, `.pre-commit-config.yaml`, `.github/workflows/ci.yml` |
| `detect-aws-credentials`, `detect-private-key` | pre-commit | `.pre-commit-config.yaml` |
| checkov (Terraform) | pre-commit and CI; every suppression is inline with a reason | `infra/**` |
| Trivy | CI image scan, fails on fixable CRITICAL findings; SARIF uploaded to code scanning. ECR basic scan on push as a second opinion (ADR-017) | `.github/workflows/ci.yml`, `modules/compute` |
| tflint, `terraform validate`, `terraform test` | pre-commit and CI | `.tflint.hcl`, `infra/modules/*/tests` |
| mypy `--strict`, ruff, pytest (85 % coverage gate on the worker) | pre-commit and CI | `services/`, `tools/` |
| Immutable image tags (`sha-<git sha>`), pinned lockfiles | always | ECR repository setting, `uv.lock`, `pnpm-lock.yaml`, `.terraform.lock.hcl` |

Evidence: `docs/evidence/phase-1/18-gitleaks.txt` (history scan clean), `docs/evidence/phase-3/16-gitleaks-detection.txt` (a fake AWS key in a throwaway file outside the repository is detected, exit code 1), `docs/evidence/phase-3/02-pr-gate-failing-checks.txt` and `02-pr-gate-merge-refused.txt` (a failing change cannot merge).

### 7.1 Checkov suppressions, with reasons

Generated from `grep '#checkov:skip' infra` and grouped. Each one sits next to the resource it applies to.

| Check | Where | Reason |
|---|---|---|
| CKV_AWS_109, 111, 356 | KMS key policy (`modules/security`) | In a key policy `*` means "this key"; access is delegated to IAM through the account root |
| CKV_AWS_111, 356 | X-Ray statements in the upload API and realtime roles | `xray:PutTraceSegments` and `PutTelemetryRecords` have no resource-level permissions |
| CKV_AWS_109, 356 | Apply role IAM statement (`infra/bootstrap/ci_roles.tf`) | Terraform must manage project roles; scoped to `uc15-<env>-*`, CI roles explicitly denied; `*` appears only in read lookups and the region-guard deny |
| CKV_AWS_18, 144, 145, CKV2_AWS_62 | State bucket (`infra/bootstrap/state.tf`) | No second bucket for access logs (CloudTrail covers who touches state); single region by design; AWS-managed key so the state outlives every stack; no notification consumer |
| CKV_AWS_18, 144, 145, 21, 19, CKV2_AWS_6, 61, 62 | Environment buckets (`modules/storage`) | Access-log bucket not worth its cost; single region (ADR-022); only originals holds personal data and uses the CMK; versioning only where it feeds idempotency; Block Public Access, lifecycle and default encryption are applied by `for_each` siblings and asserted in `tests/storage.tftest.hcl`; notifications live in `modules/messaging` |
| CKV_AWS_338 | Every log group | Fourteen-day retention is a deliberate cost choice (`08-cost.md` §4) |
| CKV_AWS_158 | FIS log group | FIS delivers through `delivery.logs.amazonaws.com`, which the project key policy does not allow; the log holds action names and task ARNs only |
| CKV_AWS_115, 116, 117, 173, 272 | Upload API, realtime and backfill Lambdas | No reserved concurrency (new accounts have an unreserved pool of about 10, stage throttling already caps rates); synchronous or best-effort invocation so a DLQ does not apply; no VPC (it would need NAT or endpoints for no isolation gain); environment holds names, not secrets, and the key policy does not list Lambda as a via-service; code signing out of scope, CI deploys over OIDC |
| CKV_AWS_309 | HTTP API routes, WebSocket `$connect` and `$disconnect`, stats route | Unauthenticated by design: "users upload photos" has no accounts (CLAUDE.md §3). Abuse is bounded by throttling, POST-policy limits, the 24 h TTL, and read-only public data |
| CKV2_AWS_51, CKV_AWS_76 | WebSocket stage | Client certificates are a REST feature; stage access logging needs the account-wide API Gateway CloudWatch role, which is shared with other workloads (ADR-036). Connection events are logged by the Lambdas instead |
| CKV_AWS_68, CKV2_AWS_47 | CloudFront distribution | No WAF: about US$5 per month plus rule fees against a free-tier budget; edge throttling is the API stage limit and the POST policy |
| CKV_AWS_86 | CloudFront distribution | No standard access logs (avoids a log bucket and its cost); CloudFront metrics and API access logs cover the evidence |
| CKV_AWS_174, CKV2_AWS_42 | CloudFront distribution | Default certificate: AWS fixes the policy at `TLSv1`; a custom domain with ACM is out of scope (ADR-035) |
| CKV_AWS_310, 374 | CloudFront distribution | One origin per path (a failover origin would need cross-region replication); public demo with no geo restriction |
| CKV_AWS_186 | Site bucket objects (`config.json`, placeholder page) | The site bucket is SSE-S3 by design |
| CKV_AWS_136 | ECR repositories | AES-256 at rest; images contain no data and a CMK would add ECR to the key policy for no gain |
| CKV_AWS_382, CKV2_AWS_5, CKV_AWS_394 | Network module | Public mode egress 443 to the internet by design with no ingress; the worker security group is attached by the worker services; AZ selection slices the first two sorted names |
| CKV2_AWS_34 | Parameter Store parameters | Non-secret configuration by design (ADR-025); the one sensitive value is a SecureString created by hand and read through a data source |

## 8. Known gaps and accepted risks

| Gap | Impact | Plan |
|---|---|---|
| **Local access uses an IAM user access key** (`default` profile), not SSO. The project's CI uses no keys, but the human's laptop does | A leaked laptop key reaches the whole account, which also hosts other projects | Open risk in `PROGRESS.md`. Prefer IAM Identity Center; rotate or delete the key after the final teardown |
| **CloudFront is not created** while the account verification case is open (ADR-035; `cdn_distribution = false` in `infra/envs/dev/cdn.auto.tfvars`) | The HTTPS-redirect, HSTS and cache-header evidence for CloudFront cannot be captured yet; the UI uploads straight to S3 with the presigned POST using `extra_cors_origins` for local previews | Flip the flag after AWS Support verifies the account; nothing else changes |
| **WebSocket stage access logs are off** (ADR-036) | No per-request gateway log for `wss://` | Connection events are in the `ws_connect`, `ws_disconnect` and `broadcast` Lambda logs. Enable `stage_access_logs` if the account owner approves the shared API Gateway CloudWatch role |
| CloudFront viewer TLS floor is `TLSv1` with the default certificate | Older TLS versions are accepted at the edge | Custom domain and ACM certificate in production |
| Public unauthenticated upload API, WebSocket and stats endpoint | Anyone can request upload permissions and open connections | Throttling, S3-enforced size and type limits, 24 h TTL, no private data exposed; production would add WAF and per-client quotas |
| No WAF, no S3 server access logs, no code signing for Lambdas | Less detective and preventive depth | Documented cost and scope trade-offs (§7.1) |
| `uc15-gha-apply` holds `PowerUserAccess` and `uc15-gha-plan` holds `ReadOnlyAccess` across the whole account | A compromised approved job could touch resources of other projects in the account | Reachable only from environments with a required reviewer; IAM and region guards and explicit denies limit the blast radius; a dedicated account would remove it |
| The GitHub OIDC provider is shared with another project (ADR-030) | If that project deletes the provider our CI roles stop working | Re-apply bootstrap with `existing_oidc_provider_arn` unset |
| Alert email address appears in Terraform state (SecureString read by a data source) | Personal data in state | State bucket is private, versioned and encrypted; CI reads names from `/uc15/<env>/ci/outputs`, never the state (ADR-033); saved plan files stay in the private state bucket, not in workflow artifacts |
| Single region | Region loss is out of scope | `07-well-architected.md` |

## 9. Evidence index

| Topic | File |
|---|---|
| No stored credentials (empty `gh secret list`; OIDC sessions by role and subject) | `docs/evidence/phase-3/01-no-stored-credentials.txt` |
| Account lock rejects a different account | `docs/evidence/phase-1/03-account-lock.txt` |
| CI trust policies and GitHub settings | `docs/evidence/phase-1/14-ci-identity.txt`, `docs/evidence/phase-3/11-github-setup.txt` |
| Bucket hardening, KMS, Parameter Store, network | `docs/evidence/phase-1/10-bucket-hardening.txt`, `16-kms.txt`, `17-parameter-store.txt`, `19-network.txt` |
| Worker policy as deployed; KMS use attributed to the worker role | `docs/evidence/phase-2/11-least-privilege.txt`, `14-kms-decrypt-cloudtrail.json` |
| Bad inputs, duplicates, DLQ | `docs/evidence/phase-2/12a-bad-inputs.json`, `12b-duplicate.json`, `12c-dlq.json` |
| Secret scanning | `docs/evidence/phase-1/18-gitleaks.txt`, `docs/evidence/phase-3/16-gitleaks-detection.txt` |
| Malware gate (E9, EICAR) | `docs/evidence/phase-4/gate-eicar.txt` |
| IAM Access Analyzer policy validation (4.7) | <!-- 4.7 Access Analyzer output --> |
| TLS checks (4.7) | <!-- 4.7 TLS evidence --> |
