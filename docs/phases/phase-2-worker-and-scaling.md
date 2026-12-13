# Phase 2 — Worker and autoscaling (the core of UC15)

**Goal:** a correct, safe, observable worker running on ECS Fargate (Graviton, Spot + On-Demand) that turns queue messages into thumbnails and ledger records, and a service that scales **0 → N → 0 on `ApproximateNumberOfMessagesVisible`**. Prove it on real AWS, including the failure paths.

**Brief coverage:** item 2 (Fargate worker polls SQS, writes thumbnails), item 3 (scale on visible messages), item 4 (metadata in DynamoDB), deliverable "worker code".

**Rubric coverage:** C2 (core services working end to end), C5 (least privilege, KMS, Parameter Store), C6 (health checks and auto-healing), C4 (rolling strategy configured).

**Read first:** `01-architecture.md` §4a, §8–10, §20 · `02-contracts.md` §1–8 (all of it) · ADR-001, 002, 003, 006, 007, 008, 013, 021, 024, 025, 026.

---

## Worker package layout (`services/worker`)

```
pyproject.toml            uv-managed; deps: boto3, pyvips (binary wheels or system libvips), pillow, pydantic-settings
src/thumbnailer/
  config.py               Settings from env (02-contracts §7); validates SHUTDOWN_GRACE_S < 110 etc.
  logging.py              JSON logger; contextvars for image_id/message_id/lane
  metrics.py              EMF writer (02-contracts §8) — flush per message, never block
  ids.py                  UUIDv7 parsing, uuid5 fallback, key pattern regex
  messages.py             parse SQS body → list[Job] | TestEvent | Unknown (02-contracts §4)
  spec.py                 thumbnail spec v1 (+ v2 `xl`), variants and formats
  sniff.py                magic-byte detection → jpeg | png | webp | None
  engine/base.py          Engine protocol: probe(path) -> Probe; render(path, spec) -> list[Output]
  engine/vips.py          pyvips: sequential access, fail on error, thumbnail(), crop="attention" for sm, autorotate, strip metadata
  engine/pillow.py        same behaviour with Pillow (for E4 only)
  storage.py              download object version to /tmp (streamed), upload outputs with Content-Type + Cache-Control
  ledger.py               claim / complete / reject / record_retry (02-contracts §6), typed results
  heartbeat.py            background extender: ChangeMessageVisibility + lease_expires_at every HEARTBEAT_S
  protection.py           ECS task scale-in protection client (${ECS_AGENT_URI}/task-protection/v1/state); no-op when not on ECS
  taskinfo.py             task ARN/AZ from ECS metadata endpoint v4 + capacity provider via DescribeTasks (once at start)
  processor.py            one Job → outcome (the business logic, no SQS knowledge)
  runner.py               receive loop, thread pool, batching, deletes, retries, SIGTERM drain, health heartbeat file
  chaos.py                CHAOS_HOOKS handling (02-contracts §7)
  health.py               `python -m thumbnailer.health`: exit 0 if heartbeat file is < 60 s old
  __main__.py             `python -m thumbnailer`
tests/                    unit + property + fixtures (generated in conftest, not binary blobs)
Dockerfile
```

## Tasks

### 2.1 Config, logging, metrics, ids
Small, fully tested modules. EMF output validated against the EMF JSON structure in a unit test.

### 2.2 Message parsing (`messages.py`)
- Handle shapes A–D from `02-contracts.md` §4; multiple records per S3 message; `unquote_plus` keys; reject keys not matching `^uploads/[0-9a-f-]{36}/original\.(jpg|png|webp)$` → fallback `uuid5` id (still processed) and log a warning.
- `hypothesis` property tests: arbitrary keys round-trip through encode → parse; malformed JSON never raises out of the parser (returns `Unknown`).

### 2.3 Ledger (`ledger.py`)
- Exact expressions from `02-contracts.md` §6. Use expression attribute names for `status`.
- `moto` tests: first claim succeeds; second claim of same version → Duplicate; expired lease can be re-claimed; complete with wrong owner fails; spec upgrade re-claim works; **two threads racing to claim → exactly one wins**.

### 2.4 Engines
- `sniff.py` before any decode; `VIPS_BLOCK_UNTRUSTED=1` set in the container env and asserted at startup (`pyvips.block_untrusted_set(True)` as a belt-and-braces call if available in the installed version).
- Probe reads the header only; reject `width × height > MAX_PIXELS` **before** decoding pixels.
- Outputs per spec; strip all metadata (`keep="none"` on libvips ≥ 8.15, `strip=True` before); auto-rotate; sRGB.
- Tests (fixtures generated in `conftest.py`): EXIF GPS present in input → absent in every output; orientation 6 input → output dimensions rotated; 20,000 × 20,000 PNG → `TOO_MANY_PIXELS` without memory spike (assert RSS growth < 50 MB with `resource.getrusage`); truncated JPEG → `CORRUPT`; text renamed `.jpg` → `UNSUPPORTED_FORMAT`; WebP/PNG/JPEG all produce 6 outputs with correct dimensions.

### 2.5 Storage
Download the **exact `versionId`** (not "latest") to a unique temp dir; always clean up (`try/finally`). Upload with `ContentType`, `CacheControl` from the contract. Retries via botocore standard retry mode.

### 2.6 Runner
- Receive with `MaxNumberOfMessages=RECEIVE_BATCH`, `WaitTimeSeconds=RECEIVE_WAIT_S`, `MessageSystemAttributeNames=["ApproximateReceiveCount","SentTimestamp"]`, `MessageAttributeNames=["All"]`.
- Thread pool of `WORKER_CONCURRENCY`; each message: parse → (TestEvent → delete) → claim → heartbeat on → process → complete/reject → delete → metrics. Retryable errors: no delete, backoff via `ChangeMessageVisibility` (02-contracts §6).
- Task protection: enable (`ExpiresInMinutes=PROTECTION_MINUTES`) when a non-empty batch arrives and protection is off or has < 3 min left; disable after two consecutive empty receives. Never call more than once per 10 s.
- **SIGTERM**: stop receiving; let in-flight finish within `SHUTDOWN_GRACE_S`; for messages received but not started, `ChangeMessageVisibility(0)` to release them immediately; disable protection; flush metrics; exit 0. Log `drain_started` / `drain_completed` with counts.
- Health: touch `/tmp/heartbeat` every loop iteration (including empty receives).
- Unit-test the runner with fakes (no AWS): shutdown during processing completes in-flight and releases the rest.

### 2.7 Container
- Multi-stage Dockerfile, `--platform linux/arm64`, Python 3.12 slim base, uv install into `/opt/venv`, non-root UID 10001, `ENV VIPS_BLOCK_UNTRUSTED=1 PYTHONUNBUFFERED=1`, `CMD ["python","-m","thumbnailer"]`.
- Verify pyvips works on ARM64 in the built image: `docker run --rm --platform linux/arm64 IMAGE python -c "import pyvips; print(pyvips.version(0), pyvips.version(1))"`.
- Image size target < 350 MB; record actual.
- `make run-local`: run the container locally against the real dev queue/buckets with the human's credentials (mounted read-only via env from `aws configure export-credentials`), for debugging.

### 2.8 `modules/compute` (part 2)
Cluster with Container Insights and capacity providers (architecture §8).

### 2.9 `modules/worker_service`
- Inputs: lane, queue URL/ARN, DLQ name, image URI, cpu/mem, capacity strategy, min/max, scaling mode, env map, alarm SNS ARN.
- Creates: log group, execution role (with `ssm:GetParameters` on the lane's parameter path + `kms:Decrypt`), task role (least privilege incl. KMS via S3/DynamoDB, architecture §9), Parameter Store entries for every worker setting, task definition whose container config comes from `secrets[].valueFrom` = parameter ARNs (only `LANE` and `AWS_REGION` as plain `environment`), service (`ignore_changes`, **rolling** deployment settings and circuit breaker from architecture §9, subnets chosen by `private_networking`), scalable target, **step scaling** out/in alarms + policies (architecture §10, `step_visible` only in this phase).
- Add the task and execution roles to the KMS key's allowed-role list (security module input).
- Instantiate for `live` and `backfill`.

### 2.10 First deploy
- `make image push` → tag `sha-<gitsha>`; set `worker_image_tag`; `make up`.
- `make deploy` script (used later by CI as reference): `describe-task-definition` latest revision of the family → swap image → `register-task-definition` → `update-service` → wait `services-stable`.
- Verify Terraform does not revert it: `make plan` shows no change to the service after `make deploy`.
- **Config without a rebuild**: change `/uc15/dev/worker/WORKER_CONCURRENCY` (via Terraform), run `aws ecs update-service --force-new-deployment`, show the new tasks log the new value at startup while the image digest is unchanged. This is the Parameter Store story for the viva.

### 2.11 `make smoke` (v1, direct S3)
Upload a fixture to `uploads/<uuidv7>/original.jpg` (the key carries the UUIDv7, so `image_id` = that UUID and the worker creates the ledger item on claim — the upload API does it in Phase 4), poll DynamoDB until `DONE` (timeout 5 min, includes scale-from-zero), verify 6 outputs exist with correct `Content-Type` and `Cache-Control`, download `md.jpg` and assert no GPS with `exiftool`.

### 2.12 Failure paths on real AWS (each saved as evidence)
- **Duplicate**: re-send the exact S3 event JSON of a `DONE` image with `aws sqs send-message` → `Outcome=Duplicate` log/metric; output objects' `LastModified` unchanged.
- **Bad inputs**: truncated JPEG → `REJECTED/CORRUPT`; pixel bomb → `REJECTED/TOO_MANY_PIXELS`; text-as-jpg → `REJECTED/UNSUPPORTED_FORMAT`.
- **Crash → DLQ**: temporarily `CHAOS_HOOKS=on` (tfvars → apply → deploy), upload one object with `x-amz-meta-chaos: crash` → three receives (`attempts = 3`) → message in `live-dlq` → alarm → email. Revert to `off` and deploy. Leave the DLQ message for Phase 5's redrive demo or redrive now with `aws sqs start-message-move-task` and show it completes.
- **Graceful stop**: during a 200-image upload, `aws ecs stop-task` on a busy task → logs show `drain_started` … `drain_completed` with in-flight count, released count; all 200 end `DONE`.
- **Auto-healing**: with one task running, upload an object with `x-amz-meta-chaos: hang` while `CHAOS_HOOKS=on` — the worker blocks its main loop and stops touching the heartbeat file, exactly like a hung process (note: `kill -STOP 1` via ECS Exec would freeze the init process, not Python, because `initProcessEnabled` is on) — so the heartbeat file goes stale → container health check fails 3× → ECS marks the task unhealthy, stops it and starts a replacement; any message it held reappears after the visibility timeout and completes. Capture ECS service events and timings.

### 2.13 First scaling run
- `tools/bulk_put.py` (simple concurrent direct-S3 uploader, human credentials; the real loadgen comes in Phase 5) → 1,000 fixtures.
- Watch with `make status --watch`; export CloudWatch graphs as PNG with `aws cloudwatch get-metric-widget-image` (queue visible, running tasks from Container Insights, alarm annotations) for the evidence folder.
- Count `DONE` for the batch (scan by key prefix list is fine at this size, or tag with a `run_id` in object metadata and query `by_run` — prefer the latter).

### 2.14 `make status` (v2)
Add ECS desired/running/pending per service, scaling mode, last scaling activity (`describe-scaling-activities`).

---

## Acceptance criteria (run `/verify-phase 2`)

| # | Criterion | How to verify |
|---|---|---|
| 1 | Code quality | `ruff check`, `ruff format --check`, `mypy --strict src`, `pytest --cov` ≥ 85 % line coverage on `src/thumbnailer` |
| 2 | Image correctness | `docker buildx imagetools inspect <uri>` shows `linux/arm64`; `docker run --rm IMAGE id -u` ≠ 0; pyvips version printed |
| 3 | End-to-end | `make smoke` passes from 0 tasks; ledger item `DONE` with all `t_*` fields, `worker_arch=arm64`, `worker_capacity` set |
| 4 | Metadata stripped | `exiftool` on downloaded outputs shows no GPS/EXIF; input had GPS (`had_gps=true`) |
| 5 | Idempotency | Duplicate replay → `Outcome=Duplicate`, outputs untouched (LastModified before/after) |
| 6 | Rejections | Three bad inputs → correct `reason_code`s, messages deleted, nothing in DLQ |
| 7 | DLQ path | Chaos object → `attempts=3`, in DLQ, alarm `ALARM`, email received; redrive completes it after hooks off |
| 8 | Graceful drain | Stop-task evidence: drain logs, 200/200 `DONE` |
| 9 | Scaling 0 → N → 0 | 1,000-image run: graph shows visible spike, desired count stepping up (≥ 3), drain, then desired 0 within ~5 min of empty; 1,000 `DONE` |
| 10 | IaC/CI ownership | After `make deploy`, `make plan` shows no service/task-def change |
| 11 | Least privilege | Task role policy JSON reviewed: only the actions/resources in architecture §9; `aws accessanalyzer validate-policy` returns no errors or security warnings |
| 12 | Idle cost | `make status` at rest: both services desired 0, queues empty |
| 13 | Config from Parameter Store | `describe-task-definition` shows `secrets[].valueFrom` ARNs under `/uc15/dev/worker/` and no other plain env vars than `LANE`, `AWS_REGION`; the concurrency-change demo shows a new value with the same image digest |
| 14 | Encrypted data works | Smoke test passes while originals are SSE-KMS and the table uses the CMK (proves KMS grants are right); CloudTrail shows `kms:Decrypt` calls via S3 by the worker task role |
| 15 | Multi-AZ placement | During the 1,000-image run, `describe-tasks` shows tasks in both AZs |
| 16 | Auto-healing | Health-check failure → task replaced automatically; service events and timestamps saved; no image lost |
| 17 | Rolling strategy | Service `deploymentConfiguration` shows 100 % / 200 % with circuit breaker rollback; a deploy's service events show new tasks started before old ones stopped |

## Pitfalls
- Downloading "latest" instead of the event's `versionId` processes the wrong bytes after an overwrite.
- Heartbeat thread must stop when the job ends, or it keeps extending a deleted message (harmless errors, noisy logs).
- `ChangeMessageVisibility` on a message whose receipt handle is stale (after redelivery) fails — treat as lease lost.
- Thread pool + libvips threads: keep `VIPS_CONCURRENCY=1`, parallelise across images; otherwise CPU oversubscription on 0.5 vCPU.
- Step adjustments are relative to the alarm threshold; with threshold 0, `[0, 50)` means 1–49 visible messages (metric > 0). Write a Terraform test that asserts the step boundaries.
- Fargate Spot capacity can be briefly unavailable; the On-Demand weight is why the live lane still scales. Note in evidence which capacity tasks ran on.
- Container Insights `RunningTaskCount` appears only once tasks have run; don't panic at empty graphs before the first run.
- `ResourceInitializationError: unable to pull secrets` = the execution role lacks `ssm:GetParameters` or `kms:Decrypt`, or (private mode later) the `ssm` endpoint is missing.
- `AccessDenied` on `GetObject` for originals with a correct S3 policy = missing KMS permission for the task role or a key policy that doesn't allow it.

## Out of scope in this phase
CI/CD (Phase 3), upload API/CloudFront/gate/backfill/backlog mode (Phase 4), full loadgen/recorder/UI (Phase 5).

## Hand-off to Phase 3
A working `make deploy` script and smoke test that CI can call; service and alarm names; the worker error metric is being emitted (needed for the rollback alarm).
