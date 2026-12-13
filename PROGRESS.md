# PROGRESS

Single source of truth for where the build is. The agent updates this file at the end of every task and every session. One line of evidence per ticked task (command + key result, or a path under `docs/evidence/`). Rubric criteria (C1–C9, see `docs/00-project-overview.md`) are noted per task so coverage is visible.

## Last session
- Date:
- Done:
- Next:
- Open risks / questions for the human:

## Human inputs needed
- [ ] AWS account ID for `expected_account_id`
- [ ] AWS CLI profile name (SSO recommended) and confirmation of region `ap-south-1`
- [ ] GitHub repository `OWNER/REPO` + `gh auth login`
- [ ] Alert email stored as SecureString (`/uc15/dev/secure/alert-email`) — and confirm the SNS email
- [ ] Monthly budget in USD (default 25)
- [ ] Approval for bootstrap apply (1.3)
- [ ] Approval + date for the staging parity run (3.9)
- [ ] Demo-week dates for `private_networking = true` (4.8 / 5E)
- [ ] Pricing Calculator estimate, cost allocation tags, Well-Architected Tool review (5E)
- [ ] Team members and roles for the contribution table (if not solo)

## Rubric coverage tracker
| Criterion | Max | Key evidence | Status |
|---|---|---|---|
| C1 Architecture | 8 | diagram (AZs/subnets), `07-well-architected.md`, WA Tool report | ☐ |
| C2 Implementation | 12 | phase 2 + 4 gates, private networking, live demo | ☐ |
| C3 IaC | 10 | `infra/`, dev + staging parity, github script, teardown/rebuild | ☐ |
| C4 CI/CD | 10 | pipelines, rolling + canary, E7 + E7b | ☐ |
| C5 Security | 8 | KMS, Parameter Store, OIDC, scans, private subnets, `security.md` | ☐ |
| C6 Monitoring | 7 | dashboard, alarms + email, auto-healing, live recovery | ☐ |
| C7 Cost | 3 | Pricing Calculator, tags, final clean-up evidence | ☐ |
| C8 Docs & Git | 5 | README, CONTRIBUTING, branch/PR history, tags | ☐ |
| C9 Demo & viva | 7 | presentation, question bank, contributions | ☐ |

---

## Phase 1 — Foundation · gate: ☐ · tag `v0.1.0`
- [ ] 1.1 Repo scaffold, tooling, first commit, branch-per-task from here (C8) —
- [ ] 1.2 Preflight and region check —
- [ ] 1.3 Bootstrap stack — human-approved apply (C3, C5) —
- [ ] 1.4 `infra/stack` + `envs/dev` + `envs/staging` (validate/plan only) (C3) —
- [ ] 1.5 Network: 2 AZs, public + private subnets, gateway endpoints, flow logs (C2) —
- [ ] 1.5a Security module: KMS key, Parameter Store, SecureString email (C5) —
- [ ] 1.6 Storage (originals SSE-KMS + Bucket Key) —
- [ ] 1.7 Messaging + S3 → SQS notification —
- [ ] 1.8 Metadata table (CMK) —
- [ ] 1.9 ECR repositories —
- [ ] 1.10 Observability baseline (SNS, budget, DLQ alarms) (C6, C7) —
- [ ] 1.11 Terraform tests —
- [ ] 1.12 `make status` v1 —
- [ ] 1.13 Event path verified on AWS —
- [ ] 1.14 Architecture diagram v0 (C1) —
- [ ] Gate: `/verify-phase 1` all PASS → `docs/evidence/phase-1/SUMMARY.md`

## Phase 2 — Worker and autoscaling · gate: ☐ · tag `v0.2.0`
- [ ] 2.1 Config, logging, metrics, ids —
- [ ] 2.2 Message parsing —
- [ ] 2.3 Ledger —
- [ ] 2.4 Engines (vips, pillow) —
- [ ] 2.5 Storage I/O —
- [ ] 2.6 Runner (heartbeat, protection, drain, health) —
- [ ] 2.7 Container —
- [ ] 2.8 Cluster —
- [ ] 2.9 worker_service module (Parameter Store secrets, rolling, step scaling) (C2, C4, C5) —
- [ ] 2.10 First deploy + `make deploy` + config-without-rebuild demo —
- [ ] 2.11 `make smoke` v1 —
- [ ] 2.12 Failure paths on AWS (duplicate, rejects, DLQ, drain, auto-healing) (C6) —
- [ ] 2.13 First scaling run (1,000 images, both AZs) —
- [ ] 2.14 `make status` v2 —
- [ ] Gate: `/verify-phase 2`

## Phase 3 — CI/CD and observability · gate: ☐ · tag `v0.3.0`
- [ ] 3.1 `tools/github_setup.sh` (variables, environments, branch protection) (C3, C8) —
- [ ] 3.2 `ci.yml` (tests, scans, gitleaks, plans for dev + staging) (C4, C5) —
- [ ] 3.3 `infra.yml` (per-environment apply with approval) —
- [ ] 3.4 `deploy-worker.yml` (rolling) (C4) —
- [ ] 3.5 Deploy safety (circuit breaker + alarm rollback) —
- [ ] 3.6 Dashboard, alarms, saved queries, auto-healing alert (C6) —
- [ ] 3.7 Smoke test hardening —
- [ ] 3.8 Rolling rollback rehearsal —
- [ ] 3.9 Staging parity run: apply, smoke, destroy — human-approved (C3) —
- [ ] 3.10 Docs + diagram updated —
- [ ] Gate: `/verify-phase 3`

## Phase 4 — Hardening and delivery · gate: ☐ · tag `v0.4.0`
- [ ] 4.1 Upload API + canary via CodeDeploy + `deploy-lambdas.yml` (C4) —
- [ ] 4.2 CloudFront delivery + `make smoke` v2 —
- [ ] 4.3 Malware gate (on and off verified) (C5) —
- [ ] 4.4 Backfill lane —
- [ ] 4.5 `backlog_per_task` mode —
- [ ] 4.6 FIS template dry run (C6) —
- [ ] 4.7 Security review + TLS checks + `docs/security.md` (C5) —
- [ ] 4.8 Private networking mode, both ways, cost measured (C2, C5) —
- [ ] 4.9 Canary rollback rehearsal (C4) —
- [ ] Gate: `/verify-phase 4`

## Phase 5 — Proof and presentation · gate: ☐ · tag `v0.5.0` → `v1.0.0` after evaluation
- [ ] 5A Tooling: corpus, loadgen (+remote), recorder, reconcile, report —
- [ ] 5B Realtime layer + 60-client check —
- [ ] 5C Web UI (5 screens) + `web.yml` —
- [ ] 5D E1 —
- [ ] 5D E2 —
- [ ] 5D E3 —
- [ ] 5D E4 —
- [ ] 5D E5 —
- [ ] 5D E6 —
- [ ] 5D E7 (rolling rollback) —
- [ ] 5D E7b (canary rollback) —
- [ ] 5D E8 —
- [ ] 5D E9 —
- [ ] 5E Final architecture diagram (C1) —
- [ ] 5E Well-Architected doc + WA Tool report (C1) —
- [ ] 5E Pricing Calculator + `08-cost.md` complete (C7) —
- [ ] 5E Final README (C8) —
- [ ] 5E Viva prep: question bank numbers, contribution table (C9) —
- [ ] 5E Presentation script incl. live recovery segment + dry run (C6, C9) —
- [ ] 5E Demo week: private networking on —
- [ ] 5E Backup video —
- [ ] 5E Teardown rehearsal —
- [ ] Gate: `/verify-phase 5`
- [ ] **After the evaluated demo:** final clean-up evidence (`08-cost.md` §6), bootstrap destroyed, tag `v1.0.0` (C7)

## Deviations log
(Every deviation from the docs, with the ADR number that records it.)
