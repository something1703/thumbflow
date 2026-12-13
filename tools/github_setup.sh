#!/usr/bin/env bash
# Repository settings as code (Phase 3.1, rubric C3/C8). Idempotent: re-running changes nothing.
# Applies: repo variables (role ARNs, account, region; never secrets), merge settings, environments dev + staging
# (human reviewer, deployments from main only), and protection on main (required `ci-ok` check, no force pushes,
# no deletions). Trunk-based (ADR-029/032): admins may still push to main; everyone else goes through a PR.
# Usage: tools/github_setup.sh [OWNER/REPO]    (needs `gh auth login` and an initialised infra/bootstrap)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO="${1:-$(gh repo view --json nameWithOwner -q .nameWithOwner)}"
BOOT="$(terraform -chdir="$ROOT/infra/bootstrap" output -json)"
b() { jq -r "$1.value" <<<"$BOOT"; }
ACCOUNT="$(b .plan_role_arn | cut -d: -f5)"

echo "== variables"
gh variable set AWS_REGION --repo "$REPO" --body "$(b .region)"
gh variable set AWS_ACCOUNT_ID --repo "$REPO" --body "$ACCOUNT"
gh variable set PLAN_ROLE_ARN --repo "$REPO" --body "$(b .plan_role_arn)"
gh variable set DEPLOY_ROLE_ARN --repo "$REPO" --body "$(b .deploy_role_arn)"
gh variable set APPLY_ROLE_ARN --repo "$REPO" --body "$(b .apply_role_arn)"
gh variable set TF_STATE_BUCKET --repo "$REPO" --body "$(b .state_bucket)"

echo "== merge settings (merge + rebase, no squash: keeps meaningful commits)"
gh api -X PATCH "repos/$REPO" -F allow_squash_merge=false -F allow_merge_commit=true -F allow_rebase_merge=true \
  -F delete_branch_on_merge=true >/dev/null

echo "== environments"
REVIEWER_ID="$(gh api user -q .id)"
for env in dev staging; do
  gh api -X PUT "repos/$REPO/environments/$env" --input - >/dev/null <<JSON
{"reviewers":[{"type":"User","id":$REVIEWER_ID}],"deployment_branch_policy":{"protected_branches":false,"custom_branch_policies":true}}
JSON
  if ! gh api "repos/$REPO/environments/$env/deployment-branch-policies" -q '.branch_policies[].name' | grep -qx main; then
    gh api -X POST "repos/$REPO/environments/$env/deployment-branch-policies" -f name=main -f type=branch >/dev/null
  fi
done

echo "== protection on main"
gh api -X PUT "repos/$REPO/branches/main/protection" --input - >/dev/null <<'JSON'
{"required_status_checks":{"strict":false,"contexts":["ci-ok"]},"enforce_admins":false,
 "required_pull_request_reviews":null,"restrictions":null,"required_linear_history":false,
 "allow_force_pushes":false,"allow_deletions":false,"required_conversation_resolution":true}
JSON

echo "== resulting settings"
gh variable list --repo "$REPO"
echo "-- secrets (must contain no AWS keys):"
gh secret list --repo "$REPO"
gh api "repos/$REPO" --jq '{allow_squash_merge, allow_merge_commit, allow_rebase_merge, delete_branch_on_merge}'
gh api "repos/$REPO/branches/main/protection" --jq '{required_checks: .required_status_checks.contexts, enforce_admins: .enforce_admins.enabled,
  force_pushes: .allow_force_pushes.enabled, deletions: .allow_deletions.enabled, conversation_resolution: .required_conversation_resolution.enabled}'
for env in dev staging; do
  gh api "repos/$REPO/environments/$env" --jq '{name, reviewers: [.protection_rules[]?|select(.type=="required_reviewers")|.reviewers[].reviewer.login], branch_policy: .deployment_branch_policy}'
  gh api "repos/$REPO/environments/$env/deployment-branch-policies" --jq '[.branch_policies[].name]'
done
