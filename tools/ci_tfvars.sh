#!/usr/bin/env bash
# CI only: write the git-ignored terraform.tfvars and backend.hcl for an env root from the committed examples plus
# repository variables (account ID, repo, state bucket). Usage: tools/ci_tfvars.sh <env>
set -euo pipefail
ENV="${1:?env}"
D="$(cd "$(dirname "$0")/.." && pwd)/infra/envs/$ENV"
: "${AWS_ACCOUNT_ID:?}" "${GITHUB_REPOSITORY:?}" "${TF_STATE_BUCKET:?}"
sed -e "s/^expected_account_id = \"[0-9]*\"/expected_account_id = \"$AWS_ACCOUNT_ID\"/" \
    -e "s#^github_repo         = \"OWNER/REPO\"#github_repo         = \"$GITHUB_REPOSITORY\"#" \
    "$D/terraform.tfvars.example" >"$D/terraform.tfvars"
echo "bucket = \"$TF_STATE_BUCKET\"" >"$D/backend.hcl"
grep -q "\"$AWS_ACCOUNT_ID\"" "$D/terraform.tfvars" && grep -q "\"$GITHUB_REPOSITORY\"" "$D/terraform.tfvars"
