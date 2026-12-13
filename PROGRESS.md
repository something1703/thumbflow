# PROGRESS

Single source of truth for where the build is. The agent updates this file at the end of every task and every session. One line of evidence per ticked task (command + key result, or a path under `docs/evidence/`). Rubric criteria (C1–C9, see `docs/00-project-overview.md`) are noted per task so coverage is visible.

## Last session
- Date: 2026-12-13
- Done: read the whole kit + ESE_UseCases.xlsx (UC15 confirmed, rubric mapped). Preflight: tools installed (tflint, checkov, gitleaks, pre-commit, exiftool, Python 3.12). Phase 1 **code** complete and committed to `main`: scaffold + hooks, preflight.sh, bootstrap, stack + dev/staging roots, all 7 Phase 1 modules, terraform tests, `make status` v1. Offline gates green: validate (3 roots), tflint, checkov 244/0, `terraform test` 10/10 (mutation-checked), ruff/mypy --strict/pytest 3/3, gitleaks clean. Switched to committing directly to `main` (ADR-029).
- Next: (1) human creates `/uc15/dev/secure/alert-email` SecureString; (2) human approves `make bootstrap`; (3) `backend.hcl` from bootstrap output → `make init plan up` (dev); (4) re-encrypt SecureString under the CMK, confirm SNS email; (5) run acceptance 1.13 + `/verify-phase 1`; (6) diagram v0 (1.14).
- Open risks / questions for the human: AWS access is an IAM user with a long-lived key (`default` profile) — contradicts CLAUDE.md §6; fine for the rubric (no keys in the repo) but SSO is recommended. GitHub repo not created yet (needed for `github_repo` in bootstrap OIDC trust and for pushing).

## Human inputs needed
- [x] AWS account ID for `expected_account_id` — 251929332238 (in git-ignored tfvars)
- [x] AWS CLI profile name and region — `default` (IAM user, see risks), `ap-south-1`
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
- [x] 1.1 Repo scaffold, tooling, first commit (C8) — `a405a2e`; pre-commit installed; trunk commits per ADR-029
- [ ] 1.2 Preflight and region check — `tools/preflight.sh` written (`make preflight`); region service-availability evidence pending
- [ ] 1.3 Bootstrap stack — human-approved apply (C3, C5) — code `5e36fa7` (checkov 87/0); **awaiting approval + github_repo**
- [ ] 1.4 `infra/stack` + `envs/dev` + `envs/staging` (validate/plan only) (C3) — code `2833404`, both roots validate; plan needs state bucket
- [ ] 1.5 Network: 2 AZs, public + private subnets, gateway endpoints, flow logs (C2) — code `4bb78c3`, not applied
- [ ] 1.5a Security module: KMS key, Parameter Store, SecureString email (C5) — code `4bb78c3`, not applied
- [ ] 1.6 Storage (originals SSE-KMS + Bucket Key) — code `93dd5e7`, not applied
- [ ] 1.7 Messaging + S3 → SQS notification — code `93dd5e7`, not applied
- [ ] 1.8 Metadata table (CMK) — code `486eeb0`, not applied
- [ ] 1.9 ECR repositories — code `486eeb0`, not applied
- [ ] 1.10 Observability baseline (SNS, budget, DLQ alarms) (C6, C7) — code `486eeb0`, not applied
- [x] 1.11 Terraform tests — `make test-tf`: messaging 5/5, storage 5/5 (mock provider; mutations caught)
- [ ] 1.12 `make status` v1 — code + tests `6171e1d` (pytest 3/3); real-AWS output pending apply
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
- 2026-12-13 — Commit directly to `main` instead of branch + PR per task (human request) → ADR-029; CONTRIBUTING.md and CLAUDE.md §5/§7 updated.
- 2026-12-13 — AWS provider 6.x deprecates GSI `hash_key`/`range_key`; `by_run` uses `key_schema` blocks (same index shape as architecture §6).
- 2026-12-13 — Env backends take the bucket from a git-ignored `backend.hcl` (from bootstrap output) so `backend.tf` holds no account-specific name.
- 2026-12-13 — Budget notifications go through the CMK-encrypted SNS topic (key policy grants budgets/cloudwatch/events) — the Phase 1 pitfall's "SNS with a policy" option.
