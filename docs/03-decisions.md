# 03 — Architecture decision records

Each decision states what we chose, what we rejected, and the consequence. These are the answers to "why did you do it this way?" in the viva. Add new ADRs at the bottom (format in CLAUDE.md §9). Never delete an ADR; supersede it.

---

## ADR-001: ECS Fargate for the worker, Lambda as a measured alternative
- Status: accepted
- Context: The brief requires a containerised worker on ECS Fargate. An expert will still ask "why not Lambda + SQS event source mapping?"
- Decision: Fargate service polling SQS. Optional stretch experiment (E10) runs the same core library in a container-image Lambda to compare cost and latency at several load levels.
- Alternatives: Lambda (simpler scaling, 15-min cap, per-invocation pricing, cold starts with native libs); EC2 Auto Scaling (patching burden).
- Consequences: we own polling, scaling and shutdown logic — which is exactly the material the brief wants examined.

## ADR-002: libvips (pyvips) as the image engine, Pillow kept for comparison
- Status: accepted
- Context: Throughput and memory per task decide task size and cost. Image decoders are also a security surface.
- Decision: `pyvips` with shrink-on-load `thumbnail`, sequential access, `VIPS_BLOCK_UNTRUSTED=1`, magic-byte allowlist before decode. `IMAGE_ENGINE=pillow` implements the same interface for E4.
- Alternatives: Pillow only (simpler, slower, more memory for large images); ImageMagick (large attack surface).
- Consequences: native dependency in the image (pyvips binary wheels or `libvips` from apt); must verify ARM64 build. Expected gains must be measured, not asserted.

## ADR-003: Idempotency through a DynamoDB ledger with leases and deterministic output keys
- Status: accepted
- Context: S3 notifications and SQS standard queues are at-least-once; duplicates and redeliveries will happen.
- Decision: conditional `UpdateItem` claim with a lease, conditional complete/reject on `lease_owner`, outputs at deterministic keys so a repeated write is harmless. Duplicate deliveries become `Outcome=Duplicate` and are measured.
- Alternatives: SQS FIFO with deduplication (S3 cannot notify FIFO queues directly; 5-minute dedup window only); "just overwrite" (wastes compute, corrupts metrics, double counts).
- Consequences: one extra DynamoDB write per image; proves correctness in E5/E6.

## ADR-004: Separate originals and thumbnails buckets, plus a prefix filter
- Status: accepted
- Context: Writing outputs into the bucket that triggers processing is the classic S3 recursion loop.
- Decision: outputs go to a different bucket; the notification also filters `uploads/`.
- Consequences: two buckets to manage; recursion is structurally impossible.

## ADR-005: Public subnets with gateway endpoints, no NAT gateway
- Status: superseded by ADR-023 (kept for history: this remains the idle/everyday mode)
- Context: Fargate tasks need to reach ECR, CloudWatch Logs, SQS, S3 and DynamoDB. A NAT gateway costs money every hour even when idle.
- Decision: tasks in public subnets with public IPs, **no inbound rules**, egress 443 only; free gateway endpoints for S3 and DynamoDB. `private_networking` flag documents the private-subnet + interface-endpoint alternative.
- Alternatives: NAT gateway (simple, hourly + per-GB cost); interface endpoints (private, hourly cost per endpoint per AZ).
- Consequences: idle cost ~0. Exposure is limited because nothing listens and the SG has no ingress; we say this trade-off out loud in the presentation.

## ADR-006: Step scaling on `ApproximateNumberOfMessagesVisible`, scale-in on total backlog, backlog-per-task as the comparison
- Status: accepted
- Context: The brief names the metric. AWS's own guidance prefers backlog per task for target tracking because raw queue depth does not account for current capacity.
- Decision: implement the brief's metric with step scaling (graduated steps, scale to zero). Scale-in uses `visible + notVisible = 0` for 3 minutes so in-flight work is never targeted. Implement backlog-per-task target tracking (+ a 0→1 step) as `scaling_mode = "backlog_per_task"` and compare in E3.
- Alternatives: target tracking directly on visible messages (wrong model: metric does not fall proportionally with capacity); custom metric publisher (extra moving part; metric math does it for free).
- Consequences: we can show measured strengths and weaknesses of the required metric instead of just using it.

## ADR-007: Terraform owns infrastructure, CI owns the running task definition, autoscaling owns the count
- Status: accepted (amended by ADR-025: worker config now lives in Parameter Store)
- Context: If Terraform also tracks the task definition revision and desired count, every `apply` reverts CI deploys and autoscaling decisions.
- Decision: services use `lifecycle.ignore_changes = [task_definition, desired_count]`. Terraform registers task definition revisions when config changes; CI deploys by taking the **latest revision of the family**, swapping the image, registering, and updating the service. Config changes therefore ship on the next CI deploy (documented in the runbook).
- Alternatives: Terraform does deploys too (slow, couples app and infra releases); CI owns everything (loses IaC review for config).
- Consequences: clear ownership; one documented step to roll out config changes.

## ADR-008: Graviton (ARM64) and a Spot/On-Demand mix
- Status: accepted
- Context: Workers are stateless and interruption-tolerant (idempotent, graceful drain). ECS supports Graviton on Fargate Spot (since September 2024).
- Decision: live lane `FARGATE_SPOT:3, FARGATE:1`; backfill lane Spot only. Spot interruption arrives as SIGTERM, which the worker already handles.
- Alternatives: all On-Demand (predictable, pricier); all Spot on the live lane (risk of no capacity during a demo).
- Consequences: cheaper task-hours; the On-Demand weight guarantees progress if Spot capacity is short. Record which capacity each image ran on.

## ADR-009: Malware gate behind a flag, all scan outcomes routed to the worker, tag-based access control
- Status: accepted
- Context: Uploads are untrusted. The brief's literal trigger is "S3 upload event → SQS".
- Decision: `malware_gate=false` keeps the literal path. `true` enables GuardDuty Malware Protection for S3; the scan-result event (all outcomes) goes to the live queue; the worker processes only `NO_THREATS_FOUND` and records the rest as `REJECTED`. A bucket policy denies reads of objects not tagged clean, exempting only the GuardDuty role.
- Alternatives: worker checks the tag after a plain S3 event (race: the scan may not have finished); Lambda-based ClamAV (we maintain signatures and scaling).
- Consequences: added latency (measured in E9), small tagging cost, defence in depth — even a compromised worker cannot read unscanned objects.

## ADR-010: AWS-managed encryption (SSE-S3, SSE-SQS, DynamoDB default), no customer-managed KMS keys
- Status: superseded by ADR-024
- Context: S3 cannot publish notifications to an SQS queue encrypted with the AWS-managed `aws/sqs` key; customer-managed keys need key-policy grants for S3 and add cost.
- Decision: SSE-SQS on queues, SSE-S3 on buckets, DynamoDB's default encryption.
- Alternatives: CMKs everywhere (key policies for S3, EventBridge, Lambda; per-key monthly cost).
- Consequences: encryption at rest everywhere without key management. Mention CMKs as the production step if key-level audit/rotation control is required.

## ADR-011: No status GSI on the images table; query by run
- Status: accepted
- Context: A GSI keyed on `status` concentrates a burst's writes onto a few partition values (`PROCESSING`, `DONE`) — a hot partition.
- Decision: GSI `by_run` (`run_id`, `created_at`). Live status counts come from metrics and the stream, not table scans.
- Consequences: reconciliation and the recorder query per run; no unbounded scans.

## ADR-012: Presigned POST through a small upload API
- Status: accepted
- Context: Users need to upload without AWS credentials, and the system should refuse oversized or wrong-type files before paying to process them.
- Decision: Lambda behind an HTTP API issues presigned **POST** policies with `content-length-range`, exact key and exact `Content-Type`, 5-minute expiry; it also creates the ledger item (`AWAITING_UPLOAD`).
- Alternatives: presigned PUT (cannot express a size *range*); uploads through API Gateway/Lambda (payload limits, double transfer).
- Consequences: limits enforced by S3 itself; the ledger knows about an upload before it lands (receipt UI starts at "accepted").

## ADR-013: Separate ECS services for live and backfill lanes
- Status: accepted
- Context: Reprocessing many old images must not slow down new uploads.
- Decision: same image, two services, each with its own queue, DLQ, scaling and capacity strategy.
- Alternatives: one service polling live first (priority logic in code, shared capacity, harder to observe).
- Consequences: isolation is structural and visible on the dashboard; E8 measures it.

## ADR-014: Deploy safety — circuit breaker plus CloudWatch alarm rollback
- Status: accepted
- Context: The circuit breaker only catches tasks that fail to start or pass health checks. A worker that starts fine but fails every job would pass it.
- Decision: also attach the `worker-error-rate` alarm to the service deployment configuration with rollback enabled.
- Consequences: a bad release rolls back automatically (E7). Alarms watched by deploys must not be left in `ALARM` by earlier experiments.

## ADR-015: GitHub Actions with OIDC and three narrowly scoped roles
- Status: accepted
- Decision: `plan` (pull requests, read-only), `deploy` (main branch, image + task definition + Lambda code + site), `apply` (GitHub environment `dev` with a required reviewer). No stored AWS keys anywhere.
- Consequences: least privilege per job; trust policies must match the exact OIDC `sub` formats (environment jobs use `environment:dev`).

## ADR-016: Realtime via DynamoDB Streams + WebSocket; aggregates via a cached stats endpoint; no control plane in the browser
- Status: accepted
- Context: The UI must show per-image progress live and system state every ~2 s for many simultaneous viewers (QR demo).
- Decision: stream-driven WebSocket pushes for image events; `GET /api/v1/stats` cached by CloudFront for 2 s so N viewers cost ~1 origin call per edge; experiments are started from the CLI, never from the UI.
- Alternatives: browsers polling SQS/ECS directly through Lambda (N × API calls, throttling); a long-running telemetry task (always-on cost).
- Consequences: small attack surface (UI is read + upload only); predictable API load.

## ADR-017: ECR basic scanning + Trivy in CI instead of Inspector enhanced scanning
- Status: accepted
- Context: Enhanced scanning is billed per image scan; basic scanning is free.
- Decision: basic scan on push, Trivy gate in CI failing on CRITICAL with a fix available.
- Consequences: good coverage at zero cost; mention enhanced scanning as the production option.

## ADR-018: Hand-built UI without component libraries
- Status: accepted
- Context: Generic dashboard templates look interchangeable and say nothing about the system.
- Decision: the architecture itself is the interface (metro-map style, see `04-ui-spec.md`), built with React + SVG + D3 modules and plain CSS tokens.
- Consequences: more design effort; a distinctive, explanatory UI.

## ADR-019: Container Insights enabled on the cluster
- Status: accepted
- Context: Backlog-per-task needs `RunningTaskCount` (Container Insights namespace); the dashboard also benefits from task-level metrics.
- Decision: enable standard Container Insights.
- Consequences: small CloudWatch metric cost during runs; disable if the budget requires and note the impact on E3.

## ADR-020: S3 Batch Operations with a generated CSV manifest for backfill
- Status: accepted
- Context: S3 Inventory's first report can take up to 48 hours.
- Decision: generate the manifest with `ListObjectVersions` (latest versions under `uploads/`), upload to `runs/batch/manifests/`, create the job with the CLI/Makefile.
- Consequences: works immediately for demo-sized datasets; Inventory documented as the at-scale option.

## ADR-021: An explicit chaos hook to exercise the DLQ path
- Status: accepted
- Context: The worker classifies bad inputs as `REJECTED` (by design), so a well-behaved worker rarely sends anything to the DLQ — but the DLQ path must be demonstrated.
- Decision: `CHAOS_HOOKS=on` (experiments only) makes objects with `x-amz-meta-chaos: crash` raise an unhandled error after claiming. Documented as test instrumentation, off by default, refused by the deploy pipeline outside experiment runs.
- Consequences: honest, repeatable DLQ and redrive demonstration (E5).

## ADR-022: Region `ap-south-1`
- Status: accepted
- Context: The team and audience are in India; all required services (Fargate Spot on Graviton, GuardDuty Malware Protection for S3, S3 Batch Operations, FIS) must exist in the region.
- Decision: `ap-south-1`, variable-driven. Phase 1 verifies service availability; if anything is missing, switch region by variable and record an ADR.

---

*ADR-023 to ADR-028 were added after checking the design against the course rubric (IT317E ESE, 70 marks). Each names the criterion it serves.*

## ADR-023: Private subnets with VPC endpoints for demo week and staging; public mode for idle dev
- Status: accepted (supersedes ADR-005)
- Rubric: C2 "Networking set up correctly", C5 "restricted security groups"
- Context: Public subnets with no inbound rules are secure in practice, but the stronger and more conventional posture is workloads with no internet route at all. Interface endpoints cost money every hour, which matters on a student budget.
- Decision: one flag, `private_networking`. `true` = tasks in private subnets across two AZs, no internet route, AWS APIs reached only through VPC endpoints whose security group accepts 443 only from the worker SG. `false` = public subnets, no inbound, used while idle to keep cost ~0. Staging always runs private; dev switches to private for demo week. VPC Flow Logs (reject-only) on in both modes.
- Alternatives: NAT gateway (simplest private egress, but hourly + per-GB cost and a public egress path we don't need); always-private (higher idle cost for no benefit while nobody is using it).
- Consequences: the switch is a rehearsed `apply` + deploy; the viva answer covers both modes, their costs and why we chose endpoints over NAT.

## ADR-024: A customer-managed KMS key for sensitive data; AWS-managed encryption where it fits better
- Status: accepted (supersedes ADR-010)
- Rubric: C5 "Encryption at rest & in transit (KMS, TLS)"
- Context: Originals are user-uploaded photos (personal data); the ledger describes them. Thumbnails are public by design. S3 cannot publish event notifications to a queue encrypted with the AWS-managed `aws/sqs` key.
- Decision: one CMK (`alias/uc15-<env>-data`, rotation on) for the originals bucket (with S3 Bucket Key), the images table, and SecureString parameters; key use restricted with `kms:ViaService`. SSE-S3 for thumbnails/site/runs (served via CloudFront; a CMK would need a CloudFront key grant to protect content that is public anyway). SSE-SQS for queues (works with S3 notifications, no key policy for S3/EventBridge to manage). TLS enforced everywhere (bucket policies, CloudFront minimum TLSv1.2_2021, HTTPS/WSS-only APIs).
- Alternatives: CMK everywhere (more key-policy surface, CloudFront grant, queue key policy for S3 and EventBridge, more KMS requests); AWS-managed only (no key-level control, audit or rotation visibility).
- Consequences: a small fixed monthly key cost; GuardDuty's plan role and the API role need KMS permissions; good viva material on Bucket Keys, key policies and why the SQS choice differs.

## ADR-025: SSM Parameter Store for configuration; Secrets Manager reserved for rotatable credentials
- Status: accepted (amends ADR-007)
- Rubric: C5 "Secrets in Secrets Manager / Parameter Store", C3 "parameterised"
- Context: The system has no passwords, API keys or tokens — everything authenticates with IAM roles, and CI uses OIDC. Configuration still needs a managed home, and the one sensitive value (the alert email, personal data) must stay out of Git.
- Decision: all worker and API settings are Parameter Store `String` parameters under `/uc15/<env>/…`, written by Terraform and injected into ECS tasks with `secrets.valueFrom`; the alert email is a `SecureString` (project CMK) created once by the human and read by Terraform through a data source. Secrets Manager is not used because there is nothing to rotate; it is the documented home for any future credential. gitleaks in pre-commit and CI proves the repository stays secret-free.
- Alternatives: environment variables baked into task definitions (config changes need a new revision; values visible in the task definition); Secrets Manager for everything (per-secret monthly cost for values that are not secrets).
- Consequences: config changes apply on the next task start without rebuilding the image; ADR-007's "config ships on the next CI deploy" now applies only to image changes and task-size/network changes.

## ADR-026: Rolling deployments for the workers, canary for the upload API
- Status: accepted
- Rubric: C4 "Appropriate strategy (blue-green / rolling / canary)", "Rollback mechanism demonstrated"
- Context: The rubric expects a named, justified strategy. The two deployable units receive work differently: workers pull from a queue; the API receives HTTP requests.
- Decision: **Workers — rolling** (`100 % / 200 %`, circuit breaker + CloudWatch-alarm rollback, graceful drain). **Upload API — canary** via a Lambda alias and CodeDeploy `LambdaCanary10Percent5Minutes` with alarm-based automatic rollback.
- Alternatives: blue/green for workers — rejected because there is no traffic to shift: both colours would consume the same queue simultaneously, so it degenerates into a more expensive rolling update; ECS blue/green behind a load balancer does not apply to a consumer with no listener. Linear for the API — fine, but canary gives a clearer demo of "small exposure, then all".
- Consequences: two rollback demonstrations (E7 workers, E7b API) with recorded timings; CodeDeploy is added solely for the API.

## ADR-027: Two environments from the same modules (dev, staging)
- Status: accepted
- Rubric: C3 "State management / environment parity", "environment-aware"
- Decision: `infra/envs/dev` and `infra/envs/staging` call the same stack with different `tfvars` (CIDR, limits, flags) and separate state keys; CI plans both; staging is applied, smoke-tested and destroyed to keep cost down, and can be recreated on demand.
- Alternatives: Terraform workspaces (easy to apply to the wrong workspace; less explicit in code review); a single environment (no parity evidence).
- Consequences: one extra plan per PR; one staging bring-up/tear-down cycle recorded as evidence.

## ADR-028: Trunk-based development with short-lived branches from day one
- Status: accepted
- Rubric: C8 "Meaningful commit history & branching strategy"
- Decision: `main` is always deployable. Every task is a branch `type/phase-task-short-name` (e.g. `feat/p2-ledger-claim`), merged by pull request (squash disabled — keep the meaningful commits) after checks pass. Conventional Commits. Tags `v0.<phase>.0` at each phase gate. Before CI exists (Phases 1–2) the same branch + PR flow is used and the agent self-reviews against the phase checklist in the PR description. Rules in `CONTRIBUTING.md`.
- Consequences: a readable history that mirrors the phases; every change traceable to a task in `PROGRESS.md`.

## ADR-029: Commit directly to `main` (trunk without task branches)
- Status: accepted (amends ADR-028)
- Rubric: C8 "Meaningful commit history & branching strategy"
- Context: The team found a branch + local merge per task slow and noisy for a small team working sequentially through phases.
- Decision: commit straight to `main` in small Conventional Commits, one per task or logical change, each referencing its `PROGRESS.md` item. `main` stays deployable: pre-commit hooks (gitleaks, fmt, validate, tflint, checkov, ruff) run before every commit, and from Phase 3 CI runs on every push. Phase-gate tags (`v0.<phase>.0`) are unchanged. Short-lived branches remain allowed for risky or experimental work.
- Alternatives: branch + PR per task (ADR-028) — more review ceremony than a sequential team needs; long-lived feature branches — merge pain, hides progress.
- Consequences: history is linear and readable phase by phase; the branching strategy we describe in the viva is "trunk-based, committing to trunk, protected by hooks and CI".

## ADR-030: Reuse an existing GitHub OIDC provider read-only
- Status: accepted
- Rubric: C5 Security, C3 IaC
- Context: IAM allows one OIDC provider per URL per account. Account 251929332238 already had `token.actions.githubusercontent.com` (client `sts.amazonaws.com`), created and tagged by another project (`Project=EdgeVault-demo`). Creating ours fails with `EntityAlreadyExists`; importing it would let our state modify or delete another project's resource (CLAUDE.md §6).
- Decision: `infra/bootstrap` takes `existing_oidc_provider_arn`. When set, the provider is referenced by ARN and not managed; when null (a clean account) bootstrap creates it as before. Isolation comes from our role trust policies, which pin `aud = sts.amazonaws.com` and an exact `sub` for repo `something1703/thumbflow` per role — the provider itself grants nothing.
- Alternatives: `terraform import` the provider (rejected: we would own another project's resource and a destroy would break it); a second provider (impossible, one per URL).
- Consequences: our teardown never touches the shared provider. If the other project deletes it, our CI roles stop working until bootstrap is re-applied with the variable unset.

## ADR-031: ECS Exec disabled on the workers (read-only root filesystem wins)
- Status: accepted
- Rubric: C5 Security, C6 Operations
- Context: architecture §9 asked for both `readonlyRootFilesystem = true` and `enable_execute_command = true`. ECS Exec runs the SSM agent inside the container, which needs a writable root filesystem, so the two cannot both work.
- Decision: keep the read-only root filesystem and set `enable_execute_command = false`. The task role therefore has no `ssmmessages:*` permissions (the one wildcard-resource grant in §9 disappears). Debugging uses structured logs, `make run-local` against the real dev queue, and the `hang` chaos hook for health-check behaviour.
- Alternatives: writable root filesystem to allow ECS Exec (weaker container hardening for a convenience feature); a debug-only task definition with Exec enabled (extra surface, rarely needed).
- Consequences: smaller task-role policy; no shell access into running tasks. Phase 2 auto-healing evidence uses the `hang` hook (02-contracts §7), which the phase file already prefers over `kill -STOP`.

## ADR-032: Phase 3 gates on a trunk-based repository
- Status: accepted (applies ADR-029 to Phase 3)
- Rubric: C4 automation, C8 branching strategy
- Context: Phase 3 assumed branch + PR for every change ("PR required" on `main`), but ADR-029 moved the team to committing straight to `main`. The pipeline still has to gate every change.
- Decision: CI (`ci.yml`) runs on every push to `main` and on every PR; one aggregate job `ci-ok` is the only required status check. Branch protection on `main`: required `ci-ok` (for PRs), no force pushes, no deletions, conversation resolution; `enforce_admins = false`, so the maintainers keep pushing directly. Short-lived PR branches are used for risky changes and for the PR-gate demonstration (plan comments for dev and staging). Terraform `apply` always runs from `infra.yml` behind the `dev`/`staging` environment approval, whichever way the change reached `main`. `terraform.tfvars` stay git-ignored; CI regenerates them from the committed examples plus repository variables (`tools/ci_tfvars.sh`); the first-revision image tag moved to a committed `seed.auto.tfvars`.
- Alternatives: require PRs for everyone (contradicts ADR-029); no branch protection (force-push/deletion of the graded history possible).
- Consequences: a broken push to `main` is caught by CI after the fact rather than before (pre-commit hooks narrow the gap); the PR path keeps the full gate for anything risky.

## ADR-033: CI reads a names-only view of each environment, never the state
- Status: accepted
- Rubric: C4 automation, C5 least privilege
- Context: CI deploys and the smoke test need resource names (buckets, table, cluster, services, ECR). The deploy role had no state access, and the state also holds the alert email. The plan role trusted only PR tokens, so `infra.yml` could not plan on `main` before the approved apply.
- Decision: the stack writes `/uc15/<env>/ci/outputs` (String, JSON of names only); tools read it with `UC15_OUTPUTS_SOURCE=ssm`. The deploy role gets `ssm:GetParameter` on that parameter and on `/uc15/<env>/worker/CHAOS_HOOKS` (deploy guard) only. The plan role also trusts `ref:refs/heads/main`. Saved plan files travel through the private state bucket (`uc15/<env>/plans/`), not workflow artifacts (public repository). The worker deploy uses `tools/deploy_worker.py` (same code as `make deploy`: latest revision -> swap image -> register -> update-service -> wait stable) rather than the render/deploy marketplace actions, so local and CI rollouts are one tested path, including the chaos guard and the rollback-rehearsal check.
- Alternatives: grant the deploy role state read (exposes the alert email and every attribute); hard-code names in workflows (breaks parity and the no-hard-coded-names rule); plan inside the approved environment job (the reviewer would approve before seeing the plan).
- Consequences: one more Terraform-managed parameter per environment; adding a name the tools need means updating the parameter.

## ADR-034: Scale-in also requires no messages sent
- Status: accepted
- Context: during the Phase 3 rollback rehearsal (1 upload/s), `uc15-dev-live-drained` went to ALARM and set the live lane to 0 tasks while uploads were still arriving. The SQS gauges `ApproximateNumberOfMessagesVisible`/`NotVisible` are sampled about once a minute, and two workers finish an image in well under a second, so under a steady trickle both gauges read 0 at every sample. The lane then flaps (scale out ~3 min later, scale in again), which adds latency and would let a deploy land on a lane with no tasks.
- Decision: the drained expression becomes `visible + in_flight + FILL(sent, 0)`, adding `NumberOfMessagesSent` (`Sum`, 60 s). The lane scales to zero only when nothing is queued, nothing is in flight and nothing arrived for 3 consecutive minutes. Scale-out is unchanged.
- Alternatives: a longer evaluation window (still wrong for any steady trickle, and slower to reach zero after real bursts); `NumberOfMessagesReceived` (counts redeliveries too, which already show up as in-flight); target tracking on backlog per task (Phase 5 comparison, ADR-008).
- Consequences: no cost change; scale-in to zero still takes 3 minutes after the last upload. The scale-to-zero evidence from Phase 2 E1 remains valid (the burst stopped arriving before the drain).
- Evidence: scaling activity 2026-12-14 00:13:50 IST "Setting desired count to 0" during run `p3-rollback-1797186882`, which finished with 765/765 DONE.

## ADR-035: CloudFront behind a flag; TLS policy of the default certificate
- Status: accepted
- Context: (1) the first apply of `modules/delivery` failed with `AccessDenied: Your account must be verified before you can add new CloudFront resources` — an account-level hold only AWS Support can lift. (2) With the default `*.cloudfront.net` certificate, CloudFront fixes the viewer security policy at `TLSv1` whatever `minimum_protocol_version` says; `TLSv1.2_2021` requires a custom domain with an ACM certificate.
- Decision: `cdn_distribution` (stack and env variable, committed as `infra/envs/<env>/cdn.auto.tfvars`) gates only the distribution; OACs, the SPA function, the headers policy, `site/config.json` and CORS stay managed. While it is false, `extra_cors_origins` lets a local `vite preview` upload straight to S3 with the presigned POST. Keep the default certificate and record `TLSv1` (checkov CKV_AWS_174 skipped with this reason); HSTS (preload) and https-only origins still apply, and S3/API Gateway endpoints enforce TLS 1.2 themselves.
- Alternatives: a custom domain + ACM certificate (needs a registered domain, out of scope §3); serving the site from a public S3 website bucket (forbidden by the safety rules); waiting for verification before any other Phase 4 apply (blocks the upload API and realtime work).
- Consequences: Phase 4 criteria 3, 4 and 15 (CDN cache hits, cache headers, CloudFront TLS evidence) wait for the AWS Support case; the TLS check in 4.7 changes to "HTTP→HTTPS redirect and HSTS on CloudFront; TLS < 1.2 refused by the S3 and API Gateway endpoints". Flip `cdn_distribution = true` after verification; nothing else changes.
- Evidence: apply error 2026-12-14 (RequestID 35e26bb4-f3e1-4005-96f5-21a9d9f0c29c).

## ADR-036: WebSocket stage without API Gateway stage logging
- Status: accepted
- Context: creating the realtime WebSocket stage with access logs failed: `CloudWatch Logs role ARN must be set in account settings to enable logging`. WebSocket (and REST) stage logging needs the region-wide API Gateway account setting `cloudWatchRoleArn`; this AWS account also hosts other workloads, so setting it changes shared account configuration (and Terraform cannot unset it on teardown).
- Decision: `stage_access_logs` (default false) in `modules/realtime`; the stage keeps throttling. Connection evidence comes from the `ws_connect` / `ws_disconnect` / `broadcast` Lambda logs (structured JSON, 14 days). The HTTP API (upload API) keeps its access logs — HTTP APIs do not need the account role.
- Alternatives: `aws_api_gateway_account` with a project role (account-wide side effect on other workloads; needs the owner's approval); REST API instead of WebSocket (no push).
- Consequences: no per-request WebSocket access log; checkov CKV_AWS_76 skipped with this reason. If the owner approves the account setting, flip `stage_access_logs = true`.
- Evidence: apply error 2026-12-14 (RequestID fd5c3d79-88d8-4e34-b02a-b7d1d349e973).

## ADR-037: Trimmed experiment set for the final evaluation
- Status: accepted
- Context: The full protocol in `05-experiments.md` (E1–E9, two runs per compared variant, a 10,000-image backfill) needs about four hours of wall-clock on one shared dev stack; experiments cannot run in parallel there because they share one queue, one service and one autoscaler, so overlapping loads would make the scaling evidence meaningless. The team chose to finish within the evaluation window instead.
- Decision: Run the experiments that prove the brief directly, on dev, one after another: E2 (1,500-image burst, 0 -> N -> 0 on `ApproximateNumberOfMessagesVisible`), E5 (bad inputs rejected with reasons, DLQ path), E9 (malware gate: EICAR blocked, 500-image gate-on run) and E7 (bad worker release rolled back by alarm, from the Phase 3 rehearsal, 1,166/1,166 images done). E1, E3, E4, E6, E7b and E8 are specified, tooled (`tools/experiment.sh`, FIS template, `deploy.sh --expect-rollback`, `backfill_manifest.py`) and reproducible with one command each, but not run for this submission.
- Alternatives: run everything on dev (about four hours); run half on staging in parallel (a second billable environment, declined by the team).
- Consequences: no measured comparison of the two scaling modes, engines or task sizes; ADR-002's task size stays the design value rather than a measured optimum. Lab pages for the unrun experiments say so instead of showing numbers.
- Evidence: `docs/experiments/`, `docs/evidence/phase-3/06-rollback.json`, `docs/evidence/phase-4/gate-eicar.txt`.

## ADR-038: UI host on one Fargate task while CloudFront is unavailable
- Status: accepted (temporary; retire when `cdn_distribution = true` applies)
- Context: AWS will not create a CloudFront distribution until the account is verified (ADR-035), so the web UI had no public address. The site bucket must stay private, and CLAUDE.md forbids EC2 instances.
- Decision: a `web_host` module runs the production UI bundle and a small Python server on one 0.25 vCPU / 0.5 GB ARM Fargate task in a public subnet with a public IP, port 8080. The server routes like the distribution (`/api/*` to the HTTP API with the prefix stripped, `/config.json` and `/build.json` from the site bucket, `/runs/*` from the runs bucket, `/t/*` from the thumbnails bucket, SPA fallback) and its task role reads only those object paths, never originals. Configuration comes from Parameter Store under `/uc15/<env>/web/`. Because the task's IP changes on every replacement, the originals CORS rule allows `http://*:8080` (a presigned POST signature, not CORS, is what authorises an upload). `make web-url` prints the current address.
- Alternatives: a small EC2 instance (forbidden by CLAUDE.md, and unmanaged OS); a public website bucket (breaks Block Public Access); an ALB or NLB for a stable name (about $16-20/month for a temporary stand-in); running the UI only on a laptop (no shareable link).
- Consequences: about $0.009/hour (~$6.50/month) while on, stopped with `web_host = false`. Plain HTTP and no stable hostname, so it is a demo address, not a production front door. Uploads, live updates (the WebSocket is direct `wss://`) and replays work exactly as they will behind CloudFront.
- Evidence: an upload from the public address reached DONE and its thumbnail was served through `/t/` (commit message of this change; `make web-url`).
