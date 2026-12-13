# Experiments: lab reports

"Scaling evidence under load" is a graded deliverable. Each experiment has a question, a hypothesis, a recorded run and a conclusion, written as one lab report in this folder. The full protocol, corpus definitions, pass criteria and the report template are in [`../05-experiments.md`](../05-experiments.md); this page is the index and a summary of the rules every run follows.

Nothing in a report may be quoted in the presentation unless it comes from a recorded run listed here. Result cells below stay `pending` until the report exists and `make reconcile` reported `lost = 0` for every run in it.

## Index

| ID | Title | Question | Load | Pass criteria (summary) | Report | Result |
|---|---|---|---|---|---|---|
| E1 | Baseline | Where does the time go for one image at low load? | 100 images from `mixed-v1`, 1 image/s, one warm task | p95 end-to-end under 5 s; all `DONE`; GPS stripped from every output | [E1-baseline.md](E1-baseline.md) | pending |
| E2 | Burst with the required policy | Does step scaling on `ApproximateNumberOfMessagesVisible` scale out, drain and return to 0? | 5,000 uploads, concurrency 64, from 0 tasks, `scaling_mode=step_visible` | `lost = 0`; both services back at 0; timeline shows spike, scale-out, drain, scale-in | [E2-burst.md](E2-burst.md) | pending |
| E3 | Required metric vs backlog per task | Which scaling mode over-provisions less under steady load? | 3,000-image burst then 10 min at 5 img/s, two runs per mode | Both modes complete with `lost = 0`; wasted task-minutes and e2e p95 compared | [E3-scaling-modes.md](E3-scaling-modes.md) | pending |
| E4 | Engine and task size | How much does libvips save over Pillow, and which task size is cheapest per image? | 1,000 images, 4 fixed tasks, `IMAGE_ENGINE` x 3 task sizes | Default task size chosen from data; architecture and ADR-002 updated | [E4-engine-and-task-size.md](E4-engine-and-task-size.md) | pending |
| E5 | Poison and the dead-letter path | Are bad inputs rejected with reasons, crashes sent to the DLQ after 3 receives, and redrive possible? | 1,000 `mixed-v1` + 30 `poison-v1` + 10 `chaos-v1`, `CHAOS_HOOKS=on` | Rejected = 30 with correct codes; DLQ 10 then 0 after redrive; `lost = 0` | [E5-poison-and-dlq.md](E5-poison-and-dlq.md) | pending |
| E6 | Chaos: kill half the workers | Is work lost when tasks die mid-burst? | 5,000-image burst, FIS `uc15-<env>-stop-half-workers` at 6 or more tasks (needs approval) | `lost = 0`; no image with two different output sets; recovery on the timeline | [E6-chaos-half-workers.md](E6-chaos-half-workers.md) | pending |
| E7 | Bad worker deploy, rolling rollback | Does a release that starts fine but fails every job roll back on its own? | 5 img/s steady, deploy with `fault_mode=fail_all` through `deploy-worker.yml` | Rollback without human action; `lost = 0`; error-rate alarm back to `OK` | [E7-rolling-rollback.md](E7-rolling-rollback.md) | pending |
| E7b | Bad API release, canary rollback | Does the canary limit the blast radius of a broken API release and roll back by itself? | 5 uploads/s through `/api/v1/uploads`, deploy with `fault_mode=api_5xx` through `deploy-lambdas.yml` | Rollback without human action; failures limited to the canary share; `lost = 0` for accepted uploads | [E7b-canary-rollback.md](E7b-canary-rollback.md) | pending |
| E8 | Backfill isolation | Can old images be reprocessed to a new spec without slowing new uploads? | 10,000 existing images, `SPEC_VERSION=2`, S3 Batch Operations, live load at 5 img/s | Live p95 within 20 % of the no-backfill baseline; all 10,000 at `spec_version = 2` with `xl` | [E8-backfill-isolation.md](E8-backfill-isolation.md) | pending |
| E9 | Security gate | Does the malware gate stop a hostile file, and what does it cost in latency? | `malware_gate=true`: 500 `mixed-v1` + 1 EICAR, then the same 500 with the gate off (needs approval) | EICAR `REJECTED/MALWARE` and unreadable; clean images processed; latency cost quantified | [E9-security-gate.md](E9-security-gate.md) | pending |

E10 (Lambda versus Fargate, stretch) is only attempted if everything above is complete and is not listed.

Evidence already captured outside a lab report (not a result for the table above): the EICAR upload with the gate on, `../evidence/phase-4/gate-eicar.txt`; first scaling run of 1,000 images, `../evidence/phase-2/13-scaling.json` and `13-graphs/`; the Phase 3 rollback rehearsal, `../evidence/phase-3/06-rollback*.{txt,json}`.

Run IDs follow `e<N>-<slug>-<nn>` (for example `e2-burst-01`), and `make report` writes `E<N>-<slug>.md` from the run ID prefix (override with `ARGS="--slug ..."`). Slugs in the table are the planned file names.

## Common protocol (every run)

Full text: [`../05-experiments.md`](../05-experiments.md) section 1.

1. **Before.** `make status`: both services at desired 0, all four queues empty, no alarm in `ALARM` (redrive or clear first, because a lingering alarm rolls back deploys). Record git SHA, `scaling_mode`, `malware_gate`, task CPU and memory, `IMAGE_ENGINE`, `WORKER_CONCURRENCY`, corpus set and load shape. Choose the `run_id`.
2. **During.** Start `make record RUN=<run_id>` first (samples every 2 s until idle). Then `make load RUN=<run_id> SHAPE=burst|steady|mix|eicar ARGS="..."`; runs of more than a few hundred images use `make load-remote` (an ECS task) so a laptop uplink does not distort the result.
3. **After.** Wait for both services to return to 0 tasks (scale-in time is part of the result). `make reconcile RUN=<run_id>` must report `lost = 0`, where `lost = accepted - (done + rejected + in DLQ + failed)` and every `DONE` image has all its outputs. Any loss is a bug, not a footnote. `make report RUN=<run_id>` writes charts (SVG and PNG), `summary.json` and the lab-report scaffold; the Question, Hypothesis and Conclusion are written by hand. The run folder `runs/<run_id>/` is uploaded so the Web UI can replay it.
4. **Fairness.** Same corpus and load shape when comparing variants; at least two runs per variant for anything compared (report both and the spread); note Spot versus On-Demand placement because it changes start-up times.
5. **Safety.** Ask the human before E6 (FIS), before E9 (gate on) and before any run larger than 5,000 images. After each run `make status` must show 0 desired tasks; `make pause` is the emergency stop.

Corpora are generated by `make corpus SET=mixed-v1|poison-v1|chaos-v1` (fixed seed, never committed). The EICAR test string is generated in memory by the load generator and never stored.

## Report format

Each report follows the template in [`../05-experiments.md`](../05-experiments.md) section 4: run IDs, git SHA and date; question; hypothesis; setup table; result (timeline chart, metrics per run); conclusion; what we changed because of this; reproduce commands. Charts are stored next to the report in `img/`.

## Numbers the presentation quotes

Taken from these reports and from nowhere else: peak throughput and tasks, time from burst to first new task (and the share due to the one-minute metric), drain time, scale-in time, steady-load e2e p95, cost per 1,000 thumbnails, images lost across all runs (must be 0), rollback time in E7 and E7b (and the share of requests exposed), auto-healing time, live p95 impact during backfill, malware-gate latency, private-networking hourly cost.
