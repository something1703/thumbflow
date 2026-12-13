# Phase 5 — Proof and presentation

**Goal:** produce the graded deliverables at a level an AWS expert respects: recorded, reproducible evidence of scaling and resilience (E1–E9), a live/replay UI that explains and shows the system, the final README and architecture diagram, a rehearsed presentation, and a proven teardown.

**Brief coverage:** deliverables "scaling evidence under load", "architecture diagram", "README"; the Free Tier/teardown note.

**Rubric coverage:** C1 (final diagram, Well-Architected review), C4/C6 (rollbacks and recovery demonstrated), C7 (Pricing Calculator, clean-up evidence), C8 (README), C9 (live demo, trade-offs, SAA-C03 answers, contributions).

**Read first:** `05-experiments.md` (all) · `04-ui-spec.md` (all) · `07-well-architected.md` · `08-cost.md` · `09-viva-question-bank.md` · `01-architecture.md` §14 · `02-contracts.md` §9–12 · ADR-016, 018.

Work in this order: **5A tooling → 5B realtime → 5C UI → 5D experiments → 5E deliverables.** The UI comes before the final experiment runs so runs can also be screen-recorded live; replay works regardless because the recorder is independent of the UI.

---

## 5A — Proof tooling (`tools/`, Python, same quality bar as the worker)

### 5A.1 `tools/corpus`
Generates `mixed-v1`, `poison-v1`, `chaos-v1` per `05-experiments.md` §2 with a fixed random seed (reproducible), writes a manifest CSV (file, format, MP, has_gps, orientation, expected outcome), uploads to `runs/corpus/<set>/`. EICAR is produced on the fly by the loadgen only when asked; never written to the repo.

### 5A.2 `tools/loadgen` (+ container + task definition)
- Async (`httpx` or `aiohttp`), uses the public upload API exactly like a browser: `POST /api/v1/uploads` → multipart POST to S3. Passes `run_id`.
- Shapes: `burst --count N --concurrency C`, `steady --rate R --duration T`, `mix --poison P --chaos K`, `eicar`. Rate limiting with a token bucket; jittered start.
- Writes a client-side log (`runs/<run_id>/client.jsonl`: image_id, accepted_at, upload_ms, http codes) — needed to prove "accepted = what the server saw".
- `make load-remote` runs it as a one-off ECS task (`loadgen` task definition, arm64, 1 vCPU/2 GB, public subnet, task role: read `runs/corpus/*`, write `runs/<run_id>/client.jsonl`). Add the task definition to `modules/compute`.

### 5A.3 `tools/recorder`
- `record --run-id X [--until-idle 300]`: samples every 2 s (`GetQueueAttributes` ×4, `DescribeServices` ×2) into memory/disk; stops when both services are at 0 and queues empty for `until-idle` seconds.
- On stop, enriches: CloudWatch 1-min series for the window (`GetMetricData`: visible, age of oldest, Container Insights running tasks, EMF latency percentiles), alarm history (`DescribeAlarmHistory`), ECS service events, Application Auto Scaling activities, FIS experiment events if any, ledger items via `by_run`.
- Writes `timeline.json`, `images.csv`, `summary.json` exactly per `02-contracts.md` §11, uploads to `runs/<run_id>/`.
- Cost estimate: task-seconds per capacity provider × prices from `config.json` (documented as an estimate).

### 5A.4 `tools/reconcile`
For a run: client log accepted count; ledger counts by status; for every `DONE` verify every spec output exists (`HeadObject`, parallel); peek DLQs (receive with visibility 30 s, do not delete, then release) and match bodies to image IDs; `lost = accepted − (done + rejected + in_dlq + failed)`; exit non-zero if `lost ≠ 0` or any `DONE` lacks outputs. Output JSON saved to `runs/<run_id>/reconcile.json`.

### 5A.5 `tools/report`
From `timeline.json`: charts as **SVG + PNG** styled with the UI tokens (paper/ink/one signal colour, Plex fonts if available): timeline (real depth vs autoscaler view vs tasks with event markers), latency percentiles, outcomes, cost table. Scaffolds `docs/experiments/E<N>-<slug>.md` from the template with numbers filled in; the agent writes Question/Hypothesis/Conclusion.

### 5A.6 Make targets
`corpus`, `record`, `load`, `load-remote`, `reconcile`, `report`, `redrive`, `pause`, `resume` (runbook §3). Unit tests for parsers, percentile maths, reconciliation arithmetic, cost estimate.

## 5B — Realtime layer (`modules/realtime`, `services/realtime`)

- Connections table (architecture §6), WebSocket API with `$connect`/`$disconnect` (topic validation: `firehose` or `image:<uuid>`), connection TTL 2 h.
- `broadcast` Lambda on the images stream (batch 100, window 1 s, `ReportBatchItemFailures`, bisect on error): per-image `image` messages, one `batch` message per invocation to firehose; delete stale connections on `GoneException`.
- `events_relay` Lambda + EventBridge rules: ECS Task State Change, ECS Service Action, CloudWatch Alarm State Change (`uc15-dev-*`) → `task` / `service` / `alarm` messages.
- `stats` Lambda on `GET /v1/stats` (`02-contracts.md` §9) with 1 s in-memory cache and `Cache-Control: max-age=2`.
- Tests: message builders vs contract (JSON Schema files in `services/realtime/schemas/` shared with the web app's types), Gone handling, topic routing.
- Load check: a script opens 60 WebSocket clients on `firehose` during a 500-image run; all receive batches; no Lambda throttles; CloudFront shows stats origin requests ~1 per 2 s per edge.

## 5C — Web UI (`web/`, deployed by `web.yml`)

Build exactly `04-ui-spec.md`. Suggested order:
1. Scaffold (Vite + React + TS strict, pnpm), tokens CSS, self-hosted Plex fonts, top bar + router + keyboard shortcuts, theme + presentation mode.
2. `PipelineSource` interface, `ReplaySource` first (develop against a real `timeline.json` from a Phase 4 run), then `LiveSource`.
3. Map screen (SVG metro line, stations from `config.json`, dot sampler, slot grid, station panel, ticker).
4. Upload screen (drop zone, QR, receipt driven by `image:<id>` topic, before/after with bytes and GPS line).
5. Timeline screen (shared time axis, four charts, event markers, replay controls).
6. Lab screen (Markdown content + `summary.json` tables + "replay this run").
7. Build screen (`build.json`, flags, cost per 1,000).
- `web.yml`: on push to `main` touching `web/**`: pnpm install/lint/test/build → `aws s3 sync dist/ s3://<site>/ --delete` (exclude `config.json`, `build.json`) with long cache for hashed assets and `no-cache` for `index.html` → CloudFront invalidation for `/index.html`.
- Tests: Vitest (dot sampler, replay clock, source adapters with fixtures), Playwright smoke against `vite preview` with a fixture run (five screens render, replay plays at 10×).
- Self-review against the UI acceptance checklist (`04-ui-spec.md` §6) with screenshots saved to `docs/evidence/phase-5/ui/`. Fix anything that drifts toward a generic dashboard look.

## 5D — Experiments

Run E1–E9 and E7b following `05-experiments.md` §1 exactly (E10 only if everything else is done). For each:
- runs recorded and uploaded, reconcile `lost = 0`, lab report written, Lab page entry added;
- update architecture/ADRs with measured values where the experiment was meant to decide something (E1 → backlog target, E4 → task size, E3 → recommendation in ADR-006).
- After each run: `make status` idle check; alarms back to `OK` before any deploy.

**Ask the human before** E6 (FIS) and E9 (gate on) runs, and before any run larger than 5,000 images.

## 5E — Deliverables and presentation

1. **Architecture diagram (final)**: `docs/architecture.svg` (+ PNG) in the UI's visual language, and a Mermaid version in the README. Must show, labelled: region; VPC with **both AZs**; public and private subnets per AZ; gateway and interface endpoints; security groups; the data flow (client → API → S3 → [GuardDuty] → SQS → ECS tasks in both AZs → S3/DynamoDB → CloudFront); DLQs; scaling loop (CloudWatch alarm → Application Auto Scaling → service); both lanes; KMS key and Parameter Store with arrows to their consumers; CI/CD path (GitHub → OIDC → ECR/ECS rolling, Lambda/CodeDeploy canary); realtime path; dev and staging as a small inset. A legend explains line styles.
2. **Well-Architected review**: finalise `07-well-architected.md` with measured numbers; the human enters the workload into the **AWS Well-Architected Tool** (free) using that document and exports the report PDF to `docs/evidence/phase-5/`.
3. **Cost (`08-cost.md`)**: the human builds the **AWS Pricing Calculator** estimate from §1–2 (the agent prepares every usage number from recorded runs), saves the share link and export; the agent fills §3 with measured cost per 1,000 thumbnails and idle costs; activate `Project`/`Env` cost allocation tags (human).
4. **README.md** (final), structured for the rubric: what & why; **architecture diagram**; requirements; brief → implementation table; **setup steps** (prerequisites, SSO profile, SecureString, bootstrap, GitHub script, `make up`, deploy); **run steps** (smoke, demo, experiments); how it scales (E2/E3 charts); deployment strategies and rollback (E7/E7b); security summary (link `docs/security.md`); monitoring (dashboard screenshot); cost (estimate link, per-1,000, idle) and **teardown**; Well-Architected summary table; experiments index; repo map; branching/commit conventions (link `CONTRIBUTING.md`); decisions index.
5. **Viva preparation**: update `09-viva-question-bank.md` placeholders with real numbers; each team member self-tests (answer aloud, mark weak ones); fill the individual-contribution table honestly from Git history (`git shortlog -sn`, PR authors).
6. **`docs/presentation.md`**: 12–15 minute script with timings, screen per segment, what to say, the numbers to quote (from `05-experiments.md` §5). It **must** include a live failure-and-recovery segment (rubric C6): with uploads flowing, stop two tasks (or use the `hang` hook) → alarm/"task replaced" email arrives → ECS replaces tasks → reconciliation shows zero lost. Also a 60-second "deployment strategies" segment showing the E7/E7b rollback timelines. Fallback plan: offline replay + recorded video.
7. **Demo week**: switch `private_networking = true` (human-approved, date planned in Phase 4), rerun smoke, keep it on until the final demo, then switch off or destroy.
8. **Backup video**: screen recording of the Map + Timeline during an E2 run, the receipt for one upload, and the failure-recovery segment (save outside Git; link in presentation notes).
9. **Teardown rehearsal** (ask the human for a time window): `make destroy` → tagging API shows nothing tagged `Project=uc15` (bootstrap excluded) → `make up` + deploy from scratch; record both durations; re-encrypt the SecureString under the new key. Confirm the stack is healthy for presentation day.
10. **Final clean-up after the evaluated demo** (rubric C7, guideline 6): run `08-cost.md` §6 in full, save evidence to `docs/evidence/final-cleanup/`, destroy bootstrap last, tag the repo `v1.0.0`.

---

## Acceptance criteria (run `/verify-phase 5`)

| # | Criterion | How to verify |
|---|---|---|
| 1 | Tooling | `make test` covers tools; `make record/load/reconcile/report` work end to end on a 200-image run |
| 2 | Every experiment E1–E9 | Lab report present with run IDs, charts, numbers; `reconcile.json` shows `lost: 0` for every run |
| 3 | Realtime | 60-client fan-out check passed; stats endpoint cached (CloudFront metrics/logs evidence) |
| 4 | UI | `04-ui-spec.md` §6 checklist fully ticked with screenshots; replay at 10× works offline after load |
| 5 | Diagram + README | `docs/architecture.svg` exists; README sections complete; all links resolve |
| 6 | Presentation | `docs/presentation.md` complete; one full dry run done with timings recorded |
| 7 | Teardown | Destroy leaves zero tagged resources (excluding bootstrap); rebuild time recorded; stack healthy afterwards |
| 8 | Cost | Total spend under the budget; idle state shows 0 tasks; Pricing Calculator link + export saved; `08-cost.md` §3 complete |
| 9 | Well-Architected | `07-well-architected.md` has measured numbers; Well-Architected Tool report PDF saved |
| 10 | Diagram completeness | Diagram shows AZs, subnets, endpoints, SGs, data flow, scaling loop, KMS/Parameter Store, CI/CD, environments — checked item by item |
| 11 | Viva readiness | Question bank placeholders filled; contribution table filled; each member has self-tested |
| 12 | Live recovery segment | Rehearsed in the dry run with timings: failure → alert → replacement → reconciliation `lost: 0` |
| 13 | Final clean-up (after evaluation) | `docs/evidence/final-cleanup/` complete per `08-cost.md` §6; repo tagged `v1.0.0` |

## Pitfalls
- Running loadgen from a laptop measures your Wi-Fi, not AWS. Use `load-remote` for anything above a few hundred images.
- CloudWatch 1-minute metrics lag; the recorder's 2-second samples are the "real" series — label both honestly in charts.
- Container Insights metrics can arrive a couple of minutes late; let the recorder wait before enriching.
- Lambda concurrency for `broadcast` scales with stream shards; batch window keeps message rates sane — don't send one WebSocket message per item to firehose.
- Don't leave `CHAOS_HOOKS=on`, `malware_gate=true` or `min_capacity > 0` after experiments; `make status` should flag all three.

## Done means
All five phase gates passed, the presentation can be given from replay alone, and the account can be returned to zero.
