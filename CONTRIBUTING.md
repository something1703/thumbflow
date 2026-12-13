# Contributing — branching, commits and reviews

These rules apply to humans and to the coding agent from the **first commit** (ADR-028). They exist so the Git history tells the story of the build phase by phase.

## Branching: trunk-based with short-lived branches

- `main` is always deployable and protected (from Phase 3: PR required, checks required, no force-push; before that, by convention).
- One branch per task in `PROGRESS.md`, named `<type>/p<phase>-<task>-<short-name>`:
  - `feat/p2-6-runner-drain`, `fix/p1-7-queue-policy`, `docs/p5-viva-bank`, `ci/p3-2-trivy-gate`, `infra/p4-3-private-endpoints`, `test/p2-3-ledger-race`
- Branches live hours to a day or two. Rebase on `main` before opening the PR; do not merge `main` into branches.
- Merge with a **merge commit or rebase-merge** (not squash) so meaningful commits survive.
- Tag each passed phase gate: `v0.1.0` (Phase 1) … `v0.5.0` (Phase 5), `v1.0.0` for the evaluated version.

## Commits: Conventional Commits

```
<type>(<scope>): <imperative summary, ≤ 72 chars>

<why this change, what it affects; reference ADRs / tasks>

Refs: PROGRESS 2.6, ADR-003
```
Types: `feat`, `fix`, `infra`, `ci`, `test`, `docs`, `refactor`, `perf`, `chore`. Scopes: `worker`, `api`, `realtime`, `web`, `infra`, `ci`, `tools`, `docs`.

Good: `feat(worker): release unstarted messages on SIGTERM`
Bad: `update`, `fix stuff`, `final`, one giant commit per phase.

Rules: one logical change per commit; tests in the same commit as the code they test; docs in the same commit as the behaviour they describe; never commit secrets, state, generated corpora or the EICAR string (gitleaks blocks most of this).

## Pull requests

Use `.github/pull_request_template.md`. Every PR states the task, what changed, how it was verified (commands + results), AWS resources created/changed/destroyed (paste the plan summary), cost impact, and rubric criteria touched. The plan comment from CI must be read before merging any `infra/**` change.

## Code style

- Python: ruff + ruff-format, mypy strict on `src/`, pytest. Small modules with one responsibility; no function longer than ~50 lines without a reason.
- Terraform: `terraform fmt`, tflint, checkov; one module per concern; every variable typed and described.
- Web: ESLint + Prettier defaults, TypeScript strict.
- Names say what things are; comments say *why*, not *what*.

## Review checklist (self-review for the agent, reviewer checklist for humans)

- [ ] Task acceptance criterion passes against real AWS (evidence linked)
- [ ] Failure paths tested, not just the happy path
- [ ] Least privilege kept; no `*` resource without a comment explaining why
- [ ] No secrets, no hard-coded ARNs/URLs/bucket names
- [ ] Docs/contracts/runbook updated if behaviour changed
- [ ] `PROGRESS.md` ticked with evidence
