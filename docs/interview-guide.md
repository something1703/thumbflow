# Thumbflow (UC15) — the interview guide

Everything about the project in one place: what we built, why, how, what we measured, what went wrong, what could be better, and the questions an interviewer is likely to ask, with answers. Every number here is from the code or from a measured run.

---

## Part 1 — Pitches

### The 30-second pitch
> "Thumbflow turns uploaded photos into thumbnails on AWS. Uploads go straight to S3, each upload becomes a message in an SQS queue, and containerised workers on ECS Fargate process the queue and write the thumbnails back to S3, recording every image's status in DynamoDB. The number of workers follows the queue depth: zero when idle, up to ten under load, then back to zero. Everything is Terraform, the worker ships through GitHub Actions with automatic rollback, and we proved it with load and failure tests: 1,220 images in a burst, zero lost, about $0.0075 of compute per thousand images."

### The 2-minute pitch (add these)
- **Decoupled**: the upload path never waits for processing. A burst just makes the queue longer.
- **At-least-once + idempotent**: SQS can deliver a message twice; a DynamoDB lease and deterministic output keys make a second delivery harmless.
- **Failure handling**: bad files are rejected with a reason code; crashes retry three times and then go to a dead-letter queue with an email alarm; bad releases roll back automatically.
- **Security**: no stored credentials anywhere (GitHub OIDC), customer-managed KMS key, configuration in Parameter Store, optional GuardDuty malware scanning that makes infected files unreadable even to an admin.
- **Cost**: Graviton (ARM) + Fargate Spot, scale to zero, no NAT gateway.
- **Proof**: a recorder samples the system every 2 seconds during tests, a reconciler proves nothing was lost, and a web UI shows the pipeline live or replays recorded runs.

---

## Part 2 — Everything we built

### 2.1 AWS resources (region ap-south-1, Mumbai; all tagged `Project=uc15`)

| Layer | Resource | Name | Purpose |
|---|---|---|---|
| Storage | S3 bucket | `uc15-dev-originals-<acct>` | Uploaded photos. Versioned, KMS-encrypted, private, TLS-only. |
| | S3 bucket | `uc15-dev-thumbnails-<acct>` | Output thumbnails under `t/{image_id}/v{spec}/{variant}`. |
| | S3 bucket | `uc15-dev-site-<acct>` | The built web UI + `config.json` (for CloudFront). |
| | S3 bucket | `uc15-dev-runs-<acct>` | Test corpora and recorded experiment runs. |
| | S3 bucket | `uc15-tfstate-<acct>` | Terraform state (versioned, native lock file). |
| Messaging | SQS | `uc15-dev-live` + `uc15-dev-live-dlq` | The main job queue and its dead-letter queue. |
| | SQS | `uc15-dev-backfill` + `-dlq` | Separate lane for re-processing old images. |
| Metadata | DynamoDB | `uc15-dev-images` | The ledger: one item per image (status, timestamps, outputs, reason). On-demand billing, stream on, TTL, point-in-time recovery, GSI on `run_id`. |
| | DynamoDB | `uc15-dev-connections` | Open WebSocket connections for the realtime UI. |
| Compute | ECS cluster | `uc15-dev` | Fargate only, Container Insights on. |
| | ECS service | `uc15-dev-worker-live` | Workers, 0–10 tasks, 0.5 vCPU / 1 GB, ARM64, Spot:On-Demand weighted 3:1. |
| | ECS service | `uc15-dev-worker-backfill` | Backfill workers, 0–4 tasks, Spot only. |
| | ECS service | `uc15-dev-web` | One 0.25 vCPU task serving the UI (ADR-038). |
| | ECS task def | `uc15-dev-loadgen` | Load generator run on demand for big tests. |
| | ECR | `uc15-dev/worker`, `/loadgen`, `/web` | Container images, immutable `sha-<git sha>` tags, scan on push. |
| API | API Gateway HTTP API + Lambda | `uc15-dev-upload-api` | `POST /v1/uploads` (presigned POST), `GET /v1/images/{id}`, `GET /v1/stats`. Alias `live`, CodeDeploy canary. |
| Realtime | API Gateway WebSocket + 5 Lambdas | `uc15-dev-rt-*` | connect, disconnect, broadcast (DynamoDB stream → browsers), events-relay (ECS/alarm events), stats. |
| Backfill | Lambda + S3 Batch Operations | `uc15-dev-backfill-enqueue` | Turns a manifest of existing images into backfill messages. |
| Security | KMS key | alias `uc15-dev-data` | Encrypts originals, the ledger, queues, logs. |
| | SSM Parameter Store | `/uc15/dev/...` | All runtime configuration; alert email as SecureString. |
| | GuardDuty Malware Protection for S3 | plan on originals | Scans every upload; EventBridge routes results to the queue. |
| | IAM roles | one per component | Least privilege; CI roles trusted only from this GitHub repo via OIDC. |
| Network | VPC `10.40.0.0/16` | 2 AZs, public + private subnets | No NAT. Free S3 + DynamoDB gateway endpoints. Interface endpoints (ECR, Logs, SQS, SSM, ECS) only in `private_networking` mode. |
| Observability | CloudWatch dashboard | `uc15-dev-pipeline` | Queue depth, tasks, latency, outcomes, errors. |
| | CloudWatch alarms | `uc15-dev-*` | Scale-out, scale-in (drained), error rate, DLQ not empty, oldest message age, API 5xx, API Lambda errors. |
| | SNS topic | alerts | Emails the team on alarms. |
| | AWS Budget | `uc15-dev-monthly` | Cost alarm from day one. |
| Delivery | CloudFront (built, flag off) | — | Blocked: account needs AWS verification (ADR-035). |
| Chaos | AWS FIS template (flag off) | — | "Stop half the workers" experiment. |

### 2.2 Code we wrote

| Directory | Language | What it is |
|---|---|---|
| `infra/bootstrap/` | Terraform | State bucket, GitHub OIDC trust, three CI roles (plan / deploy / apply). Applied once. |
| `infra/modules/*` (16 modules) | Terraform | One module per concern (network, security, storage, messaging, metadata, compute, worker_service, observability, upload_api, malware_gate, delivery, realtime, backfill, chaos, loadgen, web_host). Each has `terraform test` files with a mocked AWS provider. |
| `infra/stack/` | Terraform | Wires all modules into one environment. |
| `infra/envs/dev`, `infra/envs/staging` | Terraform | Only backend, provider and variables; both call the same stack (parity). |
| `services/worker/` | Python 3.12 | The worker package `thumbnailer` + multi-stage Dockerfile. |
| `services/upload_api/` | Python 3.12 (Lambda) | Validation + presigned POST + ledger item. |
| `services/realtime/` | Python 3.12 (Lambdas) | WebSocket connect/disconnect, broadcast, events relay, stats. |
| `services/backfill_enqueue/` | Python 3.12 (Lambda) | S3 Batch Operations → backfill queue. |
| `web/` | TypeScript + React + Vite + D3 | The five-screen UI; plain CSS, no component library. `web/host/server.py` serves it on Fargate. |
| `tools/` | Python + Bash | loadgen, recorder, reconcile, report, corpus, status, smoke, deploy, rollback rehearsal, preflight, GitHub setup. |
| `.github/workflows/` | YAML | ci, infra, deploy-worker, deploy-lambdas, web. |
| `docs/` | Markdown | Architecture, contracts, 38 ADRs, experiments, runbook, Well-Architected, cost, security, evidence, report PDF. |
| `Makefile` | Make | One entry point: `make plan`, `make up`, `make status`, `make smoke`, `make web-url`, … |

### 2.3 Inside the worker (`services/worker/src/thumbnailer/`)

| File | Job |
|---|---|
| `__main__.py`, `runner.py` | Long-poll SQS (20 s), receive up to 10 messages, run them concurrently, handle SIGTERM by finishing in-flight work. |
| `messages.py` | Parse the three message shapes: S3 event, S3 test event (deleted), GuardDuty scan result. |
| `ledger.py` | DynamoDB conditional writes: claim a lease, move status, record timings and outputs. |
| `sniff.py` | Detect the real file type from the bytes, not the extension. |
| `processor.py` | The pipeline per image: claim → download exact version → validate → render → write → mark DONE → delete message. |
| `engine/vips.py`, `engine/pillow.py` | Image engines (libvips default, Pillow as the comparison). |
| `spec.py` | Output sizes and formats (sm/md/lg × webp/jpg), spec version. |
| `storage.py` | S3 reads and writes with content type and cache headers. |
| `protection.py` | ECS task scale-in protection while busy. |
| `heartbeat.py` | Extends message visibility while a large image is still processing. |
| `metrics.py` | CloudWatch Embedded Metric Format (namespace `UC15/Pipeline`). |
| `config.py` | All settings from environment variables (filled from Parameter Store), validated with pydantic. |
| `errors.py` | Reason codes: CORRUPT, UNSUPPORTED_FORMAT, TOO_MANY_PIXELS, MALWARE, … |

---

## Part 3 — How it works

### 3.1 The normal path
1. Browser → `POST /v1/uploads` (filename, type, size). The Lambda validates (JPEG/PNG/WebP, 1 B–15 MiB), writes a ledger item `AWAITING_UPLOAD`, and returns a **presigned POST** that only allows that exact key, type and size range.
2. Browser uploads directly to the originals bucket.
3. S3 emits `ObjectCreated` → SQS live queue. (The queue policy only accepts messages from this bucket in this account.)
4. CloudWatch sees `ApproximateNumberOfMessagesVisible > 0` → step scaling adds tasks (+1 for under 50 waiting, +2 for 50–200, +4 for 200–1,000, +8 above 1,000; max 10).
5. A worker receives the message and **claims** the image with a conditional DynamoDB write (lease). A second worker with a duplicate delivery fails the condition and skips.
6. It downloads the exact object version, checks the real format and pixel count (decompression-bomb guard), auto-rotates, strips EXIF/GPS, renders six outputs with libvips.
7. Writes thumbnails to deterministic keys, marks the ledger `DONE` with per-stage timestamps, **then** deletes the message.
8. The DynamoDB stream triggers the broadcast Lambda, which pushes the change to WebSocket subscribers; the UI updates.
9. When visible + in-flight + sent have been 0 for 3 minutes, the "drained" alarm sets the service to 0 tasks.

### 3.2 When things go wrong
| Failure | What happens |
|---|---|
| Bad file (corrupt, fake, pixel bomb) | Worker marks `REJECTED` with a reason code and deletes the message. One attempt, no retries. |
| Worker crashes / bug | Message isn't deleted → reappears after the visibility timeout (120 s) → retried. After 3 receives → DLQ, ledger `FAILED`, alarm email. Fix, then redrive. |
| Duplicate delivery | Lease condition fails → skipped. Same output keys anyway. |
| Spot interruption / scale-in / deploy | SIGTERM → worker stops taking new messages, finishes in-flight ones; task protection stops scale-in killing a busy task; anything unfinished is redelivered. |
| Bad release | ECS deployment circuit breaker + error-rate alarm → automatic rollback to the previous task definition. |
| Bad API release | CodeDeploy canary (10% for 5 minutes) watches API 5xx and Lambda-error alarms → rolls the alias back. |
| AZ failure | Tasks are spread over two AZs; messages from lost tasks are redelivered. |
| Malware | GuardDuty tags `THREATS_FOUND` → worker marks `REJECTED / MALWARE` without downloading; bucket policy denies reads of anything not tagged clean. |

### 3.3 With the malware gate on
S3 → EventBridge (not SQS) → GuardDuty scans → its "scan result" event is routed by an EventBridge rule to the live queue → the worker only reads objects whose result is `NO_THREATS_FOUND`. A tag-based bucket policy is the fail-closed backstop.

### 3.4 How the UI gets its data
- **Live**: `GET /v1/stats` (polled every 2 s, cached) for counts; WebSocket for per-image status and events (alarms, scaling, task starts).
- **Replay**: the recorder's `runs/<id>/timeline.json` + `images.csv` played through the same code path.
- Screens: **Map** (metro-line architecture with live counters and worker slots), **Upload** (journey receipt), **Timeline** (queue depth vs what the autoscaler sees, tasks, latency, outcomes), **Lab** (experiment reports), **Build** (commit → image → task revision, flags, cost).

---

## Part 4 — Concepts you must be able to explain

| Term | Plain explanation |
|---|---|
| **Queue depth** | Number of messages waiting. SQS metric `ApproximateNumberOfMessagesVisible`. "Approximate" because SQS is distributed. Published to CloudWatch every 60 s. |
| **In-flight** | Received by a worker but not yet deleted (`ApproximateNumberOfMessagesNotVisible`). |
| **Visibility timeout** | How long a received message stays hidden. Ours: 120 s, extended by a heartbeat for big images. If not deleted in time, it reappears → retry. |
| **Long polling** | `ReceiveMessage` waits up to 20 s for messages instead of returning empty at once: fewer empty calls, lower cost. |
| **DLQ / redrive policy** | After `maxReceiveCount` (3) receives, SQS moves the message to the DLQ. DLQ retention (14 days) is longer than source retention (4 days) because a moved message keeps its original timestamp. |
| **At-least-once delivery** | Standard SQS may deliver a message more than once. You design for duplicates, not against them. |
| **Idempotency** | Processing twice gives the same result as once: conditional-write lease + deterministic output keys. |
| **Presigned POST** | A signed form from the server letting the client upload directly to S3, with conditions (key, content type, size range, expiry). |
| **Step scaling** | Alarm-driven; the size of the change depends on how far past the threshold the metric is. |
| **Target tracking** | AWS adjusts capacity to keep a metric at a target (like a thermostat). Best with a metric that falls as capacity rises, e.g. backlog per task. |
| **Fargate** | Serverless containers: you give CPU/memory and an image; no servers to manage. Billed per second. |
| **Fargate Spot** | Spare capacity, up to ~70% cheaper, can be reclaimed with a 2-minute warning (SIGTERM). |
| **Graviton / ARM64** | AWS's ARM CPUs, ~20% cheaper per vCPU-hour on Fargate. Image must be built for `linux/arm64`. |
| **OIDC (GitHub → AWS)** | GitHub issues a short-lived signed token per job; AWS IAM trusts it for a specific repo/environment and returns temporary credentials. No stored keys. |
| **KMS customer-managed key** | Our own encryption key with a key policy naming exactly which roles may use it; usage is auditable in CloudTrail. |
| **Parameter Store** | Central config. ECS injects parameters into the container at start through the task *execution* role. |
| **Rolling deployment** | Replace tasks gradually; circuit breaker + alarms roll back. |
| **Canary deployment** | Send a small share of traffic (10%) to the new version for a window (5 min), then all, or roll back. |
| **Terraform state + lock** | State maps code to real resources; stored in S3 with versioning; `use_lockfile = true` prevents two applies at once (no DynamoDB lock table needed). |
| **EMF (Embedded Metric Format)** | Write a JSON log line in a set shape and CloudWatch turns it into metrics, no API calls from the worker. |
| **Gateway endpoint** | Free private route from the VPC to S3/DynamoDB. Interface endpoints (for other services) are billed per hour. |

---

## Part 5 — Every design decision: why, and what we rejected

| Decision | Why | Rejected alternatives |
|---|---|---|
| **SQS between S3 and workers** (ADR-006) | Buffers bursts, gives retries (visibility timeout) and a DLQ for free, and its depth is the scaling signal the brief names. | S3 → Lambda directly (no backlog to scale on, harder to throttle and redrive); SNS (push, no buffering); Kinesis (ordered streams, shard management, overkill); EventBridge alone (no backlog/visibility semantics). |
| **Standard queue, not FIFO** | Order doesn't matter for thumbnails; idempotency handles duplicates; FIFO has throughput limits and S3 event notifications cannot target FIFO queues. | FIFO. |
| **ECS Fargate for the worker** (ADR-001) | Brief requires it; no servers; per-second billing; scales to zero; container lets us ship native libvips. | EC2 (servers to patch, idle cost); EKS (control plane cost/complexity); Lambda (would actually work for most images — honest answer — but 15-minute and memory limits on huge images, native-lib packaging, and the brief names Fargate; kept as a measured alternative). |
| **Graviton + Fargate Spot** (ADR-008) | ~20% cheaper CPU; Spot up to 70% cheaper; worker is idempotent and SIGTERM-safe so interruptions only cost a retry. Live lane weights Spot:On-Demand 3:1 so a Spot shortage cannot stop it; backfill is Spot only. | x86 On-Demand only. |
| **libvips** (ADR-002) | Streams images instead of loading them whole: faster and far less memory, which matters on 1 GB tasks with 24 MP photos. | Pillow (simpler, kept as a fallback engine, `image_engine` flag). |
| **DynamoDB ledger** (ADR-003, 011) | Serverless, on-demand, single-digit ms; conditional writes give leases and idempotency; streams feed the realtime UI; TTL removes abandoned uploads; GSI on `run_id` for experiment queries. No status GSI (hot partition risk). | RDS (always-on cost, connections); S3 object metadata (no conditional state machine). |
| **Two buckets** (ADR-004) | Writing a thumbnail can never trigger another event (no recursion), and each bucket has its own encryption and access rules. | One bucket with prefixes (one wrong filter = infinite loop). |
| **Presigned POST via a small API** (ADR-012) | Browser uploads straight to S3; S3 enforces size/type; the API stays tiny; a ledger item exists before the upload. | Proxying uploads through API Gateway/Lambda (payload limits, cost); presigned PUT (can't enforce a size range). |
| **Step scaling on visible messages** (ADR-006, 034) | Exactly what the brief asks; reacts in proportion to backlog size. Scale-in on a separate "drained" alarm (visible + in-flight + sent = 0 for 3 min) so a busy lane is never scaled to zero. | Target tracking on backlog-per-task (AWS's recommendation; built as `scaling_mode = backlog_per_task` for comparison); scaling on CPU (wrong signal for queue work). |
| **Scale to zero** | Idle compute cost $0. Cost: first image after idle waits 3–4 min. | `min_tasks = 1` (faster first response, ~$0.35/day). |
| **Separate live and backfill lanes** (ADR-013, 020) | Re-processing a million old images must not slow new uploads; each lane has its own queue, DLQ, service and limits. | One queue with priorities (SQS has no priorities). |
| **No NAT gateway** (ADR-005, 023) | NAT costs ~$32+/month idle. Dev tasks run in public subnets with a public IP and **no inbound rules**, plus free S3/DynamoDB gateway endpoints. Staging/demo can switch to private subnets + interface endpoints with one flag. | NAT gateway; private-only always. |
| **Customer-managed KMS key** (ADR-024) | Per-role control and audit of who decrypts originals and the ledger. AWS-managed encryption where a CMK adds nothing (thumbnails). | AWS-managed keys only (ADR-010, superseded). |
| **Parameter Store for config** (ADR-025) | No ARNs or names in code or task definitions; Terraform writes them; free standard tier. | Env values in task definitions (drift, visible); Secrets Manager (paid, meant for rotating credentials — we have none). |
| **GitHub Actions + OIDC, three roles** (ADR-015, 030, 033) | No AWS keys in GitHub. Plan role is read-only, deploy role only updates services/Lambdas, apply role is gated by an environment. | Access keys as repo secrets (the thing the rubric caps Security for). |
| **Rolling for workers, canary for the API** (ADR-014, 026) | Workers are queue consumers: a bad version shows up as errors and rolls back; no user traffic to split. The API serves users directly, so 10% canary limits blast radius. | Blue/green for workers (doubles capacity, no benefit for queue consumers). |
| **Terraform modules + two envs** (ADR-027) | Same code, different values: staging proves dev is reproducible. Modules are tested with `terraform test`. | CloudFormation/CDK (fine too; Terraform is in the brief); console (not reviewable, caps IaC marks). |
| **CI owns task definition, autoscaling owns count** (ADR-007) | `ignore_changes = [task_definition, desired_count]`, otherwise every `terraform apply` would fight deploys and scaling. | Terraform deploying images (slow, couples infra and app releases). |
| **GuardDuty malware gate behind a flag** (ADR-009) | Real security control for user uploads; tag-based deny fails closed. Flag keeps the brief-literal S3 → SQS path available. | Custom ClamAV container (signature updates to run, slower, more code). |
| **DynamoDB Streams + WebSocket for the UI** (ADR-016) | Push updates without the browser polling DynamoDB; no AWS credentials in the browser; stats endpoint cached. | Browser polling an API per image; AppSync (more to learn and run). |
| **Hand-built UI, no component library** (ADR-018) | The UI is the proof layer: a metro-map of the pipeline and lab reports, not a generic admin dashboard. | Grafana/QuickSight (can't show per-image journeys or replays), MUI/Tailwind templates. |
| **Region ap-south-1** (ADR-022) | Closest to the team (Mumbai); all services available. | — |
| **UI on one Fargate task while CloudFront is blocked** (ADR-038) | AWS requires account verification for CloudFront; EC2 is out of scope; public buckets are forbidden. | EC2; public website bucket; ALB (~$16–20/month for a stand-in). |

---

## Part 6 — How we built it

### 6.1 Phases
1. **Foundation** — bootstrap (state, OIDC, CI roles), network, KMS, Parameter Store, buckets, queues, table, budget, gitleaks in pre-commit and CI.
2. **Worker + autoscaling** — worker package with tests, Docker image, ECS service, step scaling, failure-path tests on real AWS, first 1,000-image scaling run.
3. **CI/CD + observability** — pipelines, alarms, dashboard, auto-rollback, rollback rehearsal.
4. **Extras** — upload API with canary, malware gate, backfill lane, realtime layer, CloudFront (blocked), chaos template.
5. **Proof** — corpus generator, load generator, recorder, reconciler, report generator, web UI, experiments, report.

### 6.2 Engineering practices
- Python: `uv`, `ruff`, `mypy --strict`, `pytest` with `moto` (mocked AWS) and `hypothesis` (property tests for parsers).
- Terraform: `fmt`, `validate`, `tflint`, `checkov` (every suppression inline with a reason), `terraform test` with a mocked provider.
- Containers: multi-stage build, ARM64, non-root user, read-only root filesystem with a writable `/tmp`, health check, immutable tags, Trivy scan in CI.
- Git: Conventional Commits straight to `main`, tags per phase gate, gitleaks in pre-commit and CI, history is graded.
- Plan → review → apply from a saved plan; account lock (`allowed_account_ids`) on the provider; default tags on everything.

### 6.3 CI/CD pipelines
| Workflow | Trigger | Does |
|---|---|---|
| `ci.yml` | every push | Lint, type-check, tests, gitleaks, checkov, tflint, Trivy. |
| `infra.yml` | `infra/**` | Terraform plan (read-only role); apply gated by the `dev` environment. |
| `deploy-worker.yml` | `services/worker/**` | Build ARM image → push `sha-<sha>` → register task definition → rolling deploy → wait → smoke test. Rolls back on alarm. |
| `deploy-lambdas.yml` | `services/**` (Lambdas) | Package → publish version → CodeDeploy canary on the alias. |
| `web.yml` | `web/**` | Lint, typecheck, Vitest, build, Playwright smoke → sync to the site bucket. |

---

## Part 7 — Results (measured on real AWS)

| Test | Result |
|---|---|
| **E2 burst** | 1,500 requested at concurrency 64; 1,220 accepted (280 refused by the API: Lambda concurrency limit 10 → 503, stage throttle → 429). All 1,220 DONE, **0 lost**. Scale-out decided at 3.5 min, first task at 3.8 min, 0 → 8 → 10 tasks, drained at 5.2 min (~14.2 images/s), back to 0 at 11 min. Processing p50/p95 0.9 / 1.5 s. **$0.0075 per 1,000 images.** |
| **E5 bad inputs** | 30 malformed files of 6 kinds: every undecodable one REJECTED with the right code (CORRUPT, UNSUPPORTED_FORMAT, TOO_MANY_PIXELS). One "corrupt-chunk WebP" still decoded fine → DONE. 0 lost, nothing in the DLQ. |
| **E7 bad deploy** | A release built to fail was deployed; error-rate alarm → automatic rollback; 1,166/1,166 DONE (90 via DLQ redrive), 0 lost. |
| **E9 malware gate** | EICAR rejected as MALWARE in ~2 s; admin `GetObject` → AccessDenied. 469/469 clean images DONE with the gate on, 0 lost. $0.014 per 1,000. |
| **Smoke** | Single upload end to end in 1.6 s on a warm task. |
| **Phase 2** | Bad inputs, duplicates, DLQ + email + redrive, graceful drain, auto-healing all verified on AWS. |

Not run (ADR-037, time): E1 baseline, E3 scaling-mode comparison, E4 engine/task size, E6 FIS chaos, E7b API canary rollback, E8 backfill isolation. All are scripted and reproducible with `tools/experiment.sh`.

---

## Part 8 — What went wrong, and what we learned

| Problem | Cause | Fix / lesson |
|---|---|---|
| CloudFront creation refused | New AWS account must be verified | Flag off (ADR-035); UI served from a Fargate task (ADR-038); Support case pending. |
| 280 of 1,500 burst uploads refused | Account Lambda concurrency quota is 10 (new-account default) + API throttle 25 rps | The bottleneck was the front door, not the workers. Fix: quota increase to 1,000. Lesson: check account quotas before load tests. |
| Scale-in fired during a steady trickle | Fast workers empty the queue between the 1-minute samples, so visible + in-flight read 0 | Added "messages sent" to the drained alarm (ADR-034). |
| Over-provisioning after the drain (4 → 8 tasks with an empty queue) | Scale-out alarm still sees the old 1-minute datapoint | Known cost of step scaling on a 1-min metric; backlog-per-task or shorter cooldowns would reduce it. |
| EICAR uploads stuck in PROCESSING | Uploaded before the GuardDuty plan was active and before the S3 notification change propagated (~5 min) | GuardDuty only scans objects uploaded after activation. Wait for propagation; worker fails closed (AccessDenied), so nothing unsafe happened. |
| Load generator crashed in ECS | It imported a module only present locally; `/tmp` not writable under read-only root | Lazy import + regression test; Dockerfile prepares `/tmp`. |
| gitleaks flagged a fake S3 version id in a test | High-entropy string | Used an obviously fake value. Shows the secret scanning works. |
| Terraform vs deploys | Both changing the same service | `ignore_changes` on task definition and desired count (ADR-007). |

---

## Part 9 — Limitations and how it could be better

1. **Scale-from-zero takes 3–4 minutes** (1-minute SQS metrics + task start). Better: keep one warm task; or a Lambda on the S3 event that sets desired count ≥ 1 immediately; or publish a custom high-resolution depth metric (10 s); or target tracking on backlog per task.
2. **Upload edge limits** — raise the Lambda concurrency quota; set reserved concurrency on the upload Lambda; tune API throttling.
3. **No HTTPS for the UI yet** — finish CloudFront verification; add a custom domain with ACM certificate and WAF.
4. **No authentication** — the API is public by design (brief scope). Production: Cognito or an API key, per-user quotas, WAF rate rules.
5. **Single region** — production would add S3 Cross-Region Replication, DynamoDB global tables and a second stack.
6. **Six experiments not run** — especially E3 (scaling-mode comparison) and E6 (chaos) would strengthen the evidence.
7. **Staging never applied** — the parity environment exists in code only.
8. **Account hygiene** — local work used an IAM user key, not SSO; the budget covers the whole shared account.
9. **Images could be faster** — smaller task sizes or Lambda for small images; AVIF output; resize-on-demand at the CDN edge instead of pre-rendering six sizes.
10. **Observability** — X-Ray tracing across API → queue → worker; per-image trace id in logs is there, a full trace map is not.

---

## Part 10 — Interview questions with answers

### Architecture
**Q: Walk me through the architecture.** Upload API issues a presigned POST → browser uploads to S3 → S3 event to SQS (or via GuardDuty when the gate is on) → Fargate workers poll SQS → thumbnails to S3, status in DynamoDB → stream → WebSocket → UI. CloudWatch alarms on queue depth drive ECS step scaling 0–10.

**Q: Why "decoupled"? What does the queue buy you?** The producer (uploads) and consumer (workers) run at different speeds and fail independently. The queue absorbs bursts, retries failures automatically, isolates poison messages in a DLQ, and gives us the scaling signal.

**Q: Why not trigger Lambda directly from S3?** No backlog to observe or throttle, retries are limited and less visible, and the brief asks for queue-depth scaling on Fargate. Honestly, for small images Lambda would be simpler and scale faster; Fargate wins on large images (no 15-minute/10 GB limits), native libraries and the brief's requirement.

**Q: Why two buckets?** So thumbnail writes can't trigger new events (recursion), and so originals (KMS, versioned, malware-gated) and thumbnails (public-ish delivery) have different policies.

**Q: How does the UI get real-time data without AWS credentials?** DynamoDB Streams → broadcast Lambda → API Gateway WebSocket. Aggregates come from a cached `/v1/stats` Lambda. The browser never touches AWS APIs directly.

**Q: What happens if an AZ goes down?** Tasks run in two AZs; ECS replaces lost tasks in the healthy AZ; their in-flight messages reappear after the visibility timeout. S3, SQS and DynamoDB are regional and multi-AZ already.

**Q: RPO / RTO?** Worker or AZ loss: RPO 0, RTO minutes. Bad deploy: RPO 0, automatic rollback. Deleted original: recoverable for 7 days (versioning). Ledger corruption: point-in-time recovery (≤ 5 min RPO). Region loss: out of scope.

### SQS
**Q: What is queue depth and which metric?** Messages waiting: `ApproximateNumberOfMessagesVisible`. In-flight is `ApproximateNumberOfMessagesNotVisible`. Both are published once a minute.

**Q: What is the visibility timeout and how did you choose it?** 120 s: comfortably above p99 processing (~2 s) plus download/upload time, and a heartbeat extends it for very large images. Too short → duplicates; too long → slow retries after a crash.

**Q: How do you handle duplicates?** Standard SQS is at-least-once. The worker claims each image with a DynamoDB conditional write (lease); outputs go to deterministic keys, so a repeat overwrites identical files.

**Q: Why maxReceiveCount = 3?** Enough to ride out transient errors (throttling, a Spot interruption) without retrying a real bug forever.

**Q: Why is DLQ retention longer than the source queue?** Moved messages keep their original enqueue time; if the DLQ retention were shorter, they could expire as soon as they arrive.

**Q: How do you recover messages from the DLQ?** Fix the cause, then SQS redrive (`make redrive`) moves them back to the source queue. Used in E7: 90 messages redriven, all DONE.

**Q: What is the S3 test event?** When you configure the notification, S3 sends an `s3:TestEvent`. The worker recognises and deletes it.

**Q: Why long polling?** 20 s waits reduce empty receives (cost and API calls) and latency.

### Scaling
**Q: How does autoscaling work exactly?** A CloudWatch alarm on visible messages > 0 (1-minute period, 1 datapoint) triggers a step-scaling policy: +1 task for 0–50 messages, +2 for 50–200, +4 for 200–1,000, +8 above, 60 s cooldown, max 10. A separate "drained" alarm (visible + in-flight + sent = 0 for 3 minutes) sets exactly 0.

**Q: Why not target tracking?** The brief names the visible-messages metric, which is not proportional to capacity (more tasks don't lower "visible" smoothly). AWS's recommended approach is target tracking on **backlog per task** (visible ÷ running); we built it as `scaling_mode = backlog_per_task` for comparison.

**Q: Why did scale-out take 3.5 minutes in E2?** SQS publishes once a minute, the alarm needs a datapoint, then the scaling action, then Fargate task start (image pull, ~20–30 s). Improvements: keep a warm task, kick desired count from an S3-event Lambda, custom 10-second metric.

**Q: Why include "sent" in the scale-in alarm?** Under a steady trickle, fast workers empty the queue between 1-minute samples, so visible + in-flight read 0 while work is still arriving. Adding sent prevents scaling a busy lane to zero (ADR-034).

**Q: How do you stop scale-in killing a task mid-image?** ECS task scale-in protection while the worker is busy, plus SIGTERM handling that finishes in-flight messages; anything left is redelivered.

**Q: Why max 10 tasks?** Cost guard for a student account and the Fargate quota; the setting is a variable (and raising it above 20 needs approval by our own rules).

**Q: What throughput did you get?** ~14.2 images/s with 8–10 tasks of 0.5 vCPU, ~0.9 s processing p50 per image.

### Fargate / containers
**Q: Why Fargate Spot? Isn't it risky?** The worker is idempotent and handles SIGTERM, so an interruption costs a retry, not an image. The live lane weights Spot:On-Demand 3:1 so it keeps running even if Spot capacity disappears.

**Q: Why ARM64?** Cheaper per vCPU-hour; libvips performs well on it. Pitfall: building on an x86 laptop without `--platform linux/arm64` gives `exec format error`.

**Q: Container security?** Non-root user, read-only root filesystem with a `/tmp` volume, no inbound ports, minimal base image, Trivy + ECR scanning, immutable tags, ECS Exec disabled.

**Q: Why immutable `sha-<git sha>` tags instead of `latest`?** You always know exactly which commit is running, and rollback means pointing at a previous tag that can't have changed.

**Q: Execution role vs task role?** Execution role: what ECS itself needs to start the task (pull from ECR, write logs, read Parameter Store, decrypt). Task role: what the code needs (read originals, write thumbnails, update the ledger, receive/delete messages).

### DynamoDB
**Q: Table design?** Partition key `image_id` (high-cardinality UUIDv7, even spread). GSI on `run_id` + `created_at` for experiment queries. On-demand billing. Stream with new and old images. TTL on abandoned uploads. PITR on.

**Q: Why no GSI on status?** Low-cardinality key → hot partition; we query by run instead (ADR-011).

**Q: How does the lease work?** `UpdateItem` with a condition like "status is QUEUED or lease expired"; it sets owner and expiry. A second worker's write fails the condition, so it skips.

**Q: Why DynamoDB over RDS?** Key-value access, serverless, pay per request, conditional writes and streams built in, no connections to manage from many tasks.

### Security
**Q: How do credentials work with no keys anywhere?** CI uses GitHub OIDC → temporary role credentials, trust pinned to this repository and environment. Workloads use IAM roles. Locally, the human's CLI profile. gitleaks in pre-commit and CI blocks committed secrets.

**Q: How is data encrypted?** At rest: KMS customer-managed key for originals, the ledger, queues and logs; SSE-S3 for thumbnails. In transit: TLS-only bucket policies, HTTPS APIs.

**Q: How is the upload secured?** Presigned POST conditions (exact key, content type, 1 B–15 MiB, short expiry); the worker re-validates the real format and pixel count; GPS stripped; optional malware scan.

**Q: How does the malware gate fail closed?** The bucket policy denies `GetObject` on any object not tagged `NO_THREATS_FOUND`. If a scan result is missing, nobody can read the file — not even the worker.

**Q: What is least privilege here, concretely?** Each component has its own role with only its actions on its resources, e.g. the UI host can read only `config.json`, `runs/*` and `t/*`, never originals; CI's plan role is read-only.

**Q: What's a decompression bomb?** A small file that expands to a huge image in memory (e.g. 20,000 × 20,000). We read the dimensions from the header and refuse above 50 MP before decoding.

### IaC / CI/CD
**Q: How is Terraform organised?** 16 single-purpose modules → one `stack` → thin env roots (`dev`, `staging`) with only backend, provider and values. Modules never configure providers.

**Q: Where is state and how is it locked?** S3 bucket (versioned, encrypted) with Terraform 1.10's native S3 lock file. Created by a separate bootstrap config with local state.

**Q: How do you avoid Terraform fighting CI and autoscaling?** `lifecycle { ignore_changes = [task_definition, desired_count] }` on ECS services (ADR-007).

**Q: How do you stop applying to the wrong account?** `allowed_account_ids` on the provider, plus a preflight script that checks the caller identity.

**Q: How does the worker deploy and roll back?** Push → CI builds and pushes `sha-<sha>` → new task definition revision → ECS rolling update with deployment circuit breaker and CloudWatch alarm rollback → smoke test. Proven in E7.

**Q: How does the API canary work?** CodeDeploy shifts 10% of the Lambda alias to the new version for 5 minutes, watching API 5xx and Lambda error alarms; on alarm it shifts back.

**Q: How do you test Terraform?** `terraform test` with a mocked AWS provider (assertions such as "UI host never reads originals"), plus validate, tflint and checkov in CI.

### Cost
**Q: What does it cost?** Fargate ARM: $0.02383 per vCPU-hour, $0.00261 per GB-hour. A 0.5 vCPU / 1 GB task is ~$0.0145/hour On-Demand, ~$0.0044 on Spot. Measured: $0.0075 of compute per 1,000 images. Idle: storage, the KMS key ($1/month), small CloudWatch charges, plus the UI task (~$0.009/hour) while it's on.

**Q: How did you keep costs down?** Scale to zero, Spot, Graviton, no NAT gateway (gateway endpoints are free), on-demand DynamoDB, 14-day log retention, budget alarm from day one, tags for cost allocation.

**Q: Biggest hidden cost risks?** NAT gateways, interface endpoints (hourly, per AZ), forgotten load-test tasks, CloudWatch Logs volume, GuardDuty scanning per GB.

### Testing and proof
**Q: How did you prove nothing was lost?** The reconciler compares what the load generator says was accepted against the ledger: `lost = accepted − (done + rejected + in DLQ + failed)` must be 0. It was 0 in every run.

**Q: How did you test failures?** A poison corpus (truncated, header-only, random bytes, renamed text, pixel bomb), a chaos hook that crashes the worker to exercise the DLQ, a deliberately broken release for rollback, EICAR for malware, a drain test for SIGTERM.

**Q: What did testing reveal?** The upload edge (Lambda concurrency quota of 10), not the workers, was the bottleneck; scale-in needed the "sent" metric; GuardDuty activation timing.

### Behavioural / reflection
**Q: What would you do differently?** Check account quotas and CloudFront verification on day one; start with backlog-per-task scaling plus one warm task for latency; run E3 and E6.

**Q: Hardest bug?** Scale-in flapping under steady load: the metric looked "empty" between samples. Found it from the recorder's 2-second samples vs the 1-minute CloudWatch view, fixed with ADR-034.

**Q: How would this go to production?** Auth (Cognito/WAF), CloudFront + custom domain, raised quotas, private networking always on, multi-region replication for originals, X-Ray tracing, on-call runbooks (already in `docs/06-runbook.md`).

---

## Part 11 — Numbers cheat sheet

| Thing | Value |
|---|---|
| Region | ap-south-1 (Mumbai), 2 AZs |
| Worker task | 0.5 vCPU, 1 GB, ARM64, Spot:On-Demand 3:1 |
| Live lane | 0–10 tasks; backfill 0–4 |
| Scale-out steps | +1 (<50), +2 (50–200), +4 (200–1,000), +8 (>1,000); cooldown 60 s |
| Scale-in | visible + in-flight + sent = 0 for 3 min → 0 tasks |
| Visibility timeout | 120 s (heartbeat extends) |
| Long polling | 20 s |
| maxReceiveCount | 3 |
| Retention | queue 4 days, DLQ 14 days, logs 14 days |
| Upload limits | JPEG/PNG/WebP, 1 B–15 MiB, ≤ 50 MP |
| Outputs | 6 files: sm/md/lg × WebP/JPEG, GPS stripped |
| API throttle | 25 rps, burst 50 |
| Lambda concurrency (account) | 10 |
| Canary | 10% for 5 minutes |
| E2 | 1,220 DONE, 0 lost, 0→8→10→0, 14.2 img/s, $0.0075/1,000 |
| Smoke | 1.6 s end to end, warm |
| ADRs | 38 |
| Terraform modules | 16 |

## Part 12 — Links
- Live UI: http://65.1.2.47:8080 (run `make web-url` if it changed)
- API stats: https://o7w04vpx0a.execute-api.ap-south-1.amazonaws.com/v1/stats
- WebSocket: wss://jyoddplf04.execute-api.ap-south-1.amazonaws.com/dev
- Repository: https://github.com/something1703/thumbflow
- AWS console sign-in: https://251929332238.signin.aws.amazon.com/console (region Mumbai)
- CloudWatch dashboard: https://ap-south-1.console.aws.amazon.com/cloudwatch/home?region=ap-south-1#dashboards/dashboard/uc15-dev-pipeline
- All our resources: Tag Editor, tag `Project = uc15`: https://ap-south-1.console.aws.amazon.com/resource-groups/tag-editor/find-resources?region=ap-south-1
