#!/usr/bin/env bash
# Preflight (/preflight, docs/06-runbook.md): identity, region, tools, Fargate quotas, idle cost.
# Read-only. Exits non-zero if anything that must hold before touching AWS does not.
set -uo pipefail

ENV="${1:-dev}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TFVARS="$ROOT/infra/envs/$ENV/terraform.tfvars"
PROJECT="uc15"
FAIL=0

row() { printf '%-30s %-46s %s\n' "$1" "$2" "$3"; }
ok() { row "$1" "$2" "OK"; }
warn() { row "$1" "$2" "WARN"; }
bad() { row "$1" "$2" "FAIL"; FAIL=1; }

tfvar() { # tfvar NAME -> value of a simple `name = "value"` / `name = value` line
  [ -f "$TFVARS" ] || return 0
  sed -nE "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*\"?([^\"#]*)\"?.*/\1/p" "$TFVARS" | head -1 | tr -d ' '
}

version_ge() { [ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -1)" = "$2" ]; }

printf '%-30s %-46s %s\n' "CHECK" "RESULT" "STATUS"
printf '%.0s-' {1..86}; echo

# 1. Identity and account lock
EXPECTED="$(tfvar expected_account_id)"
if IDENT="$(aws sts get-caller-identity --output json 2>/dev/null)"; then
  ACCOUNT="$(jq -r .Account <<<"$IDENT")"
  ARN="$(jq -r .Arn <<<"$IDENT")"
  if [ -z "$EXPECTED" ]; then
    bad "account lock" "no expected_account_id in $ENV tfvars"
  elif [ "$ACCOUNT" = "$EXPECTED" ]; then
    ok "account lock" "$ACCOUNT"
  else
    bad "account lock" "caller $ACCOUNT != expected $EXPECTED"
  fi
  case "$ARN" in
    *:user/*) warn "principal type" "IAM user (long-lived key) - prefer SSO" ;;
    *) ok "principal type" "${ARN##*:}" ;;
  esac
else
  bad "aws identity" "sts get-caller-identity failed (AWS_PROFILE=${AWS_PROFILE:-unset})"
fi

# 2. Region
WANT_REGION="$(tfvar region)"; WANT_REGION="${WANT_REGION:-ap-south-1}"
HAVE_REGION="${AWS_REGION:-$(aws configure get region 2>/dev/null)}"
[ "$HAVE_REGION" = "$WANT_REGION" ] && ok "region" "$HAVE_REGION" || bad "region" "${HAVE_REGION:-unset} != $WANT_REGION"

# 3. Tools
check_tool() { # name min-version version-command...
  local name="$1" min="$2"; shift 2
  local v
  if ! v="$("$@" 2>/dev/null | grep -Eo '[0-9]+\.[0-9]+(\.[0-9]+)?' | head -1)" || [ -z "$v" ]; then
    bad "tool $name" "missing (see docs/06-runbook.md §1)"; return
  fi
  if [ -n "$min" ] && ! version_ge "$v" "$min"; then bad "tool $name" "$v < $min"; else ok "tool $name" "$v"; fi
}
check_tool terraform 1.10 terraform version
check_tool docker-buildx "" docker buildx version
check_tool python3.12 3.12 uv run --no-project --python 3.12 python --version
check_tool uv "" uv --version
check_tool node 22 node --version
check_tool pnpm "" pnpm --version
check_tool gh "" gh --version
check_tool tflint "" tflint --version
check_tool checkov "" checkov --version
check_tool trivy "" trivy --version
check_tool gitleaks "" gitleaks version
check_tool jq "" jq --version
check_tool exiftool "" exiftool -ver

# Stop before any further AWS call if identity/account/region failed.
if [ "$FAIL" -ne 0 ]; then echo; echo "Preflight FAILED - do not touch AWS."; exit 1; fi

# 4. Fargate vCPU quotas vs max_tasks x task vCPU (report only, never request increases)
QUOTAS="$(aws service-quotas list-service-quotas --service-code fargate \
  --query "Quotas[?contains(QuotaName, 'vCPU')].[QuotaName,Value]" --output text 2>/dev/null)"
NEED="$(awk -v a="$(tfvar max_tasks_live)" -v b="$(tfvar max_tasks_backfill)" \
  'BEGIN{a=(a==""?10:a); b=(b==""?4:b); print (a+b)*0.5}')"
if [ -n "$QUOTAS" ]; then
  while IFS=$'\t' read -r name value; do
    if awk -v v="$value" -v n="$NEED" 'BEGIN{exit !(v>=n)}'; then ok "quota ${name:0:28}" "$value vCPU (need $NEED)"
    else warn "quota ${name:0:28}" "$value vCPU < need $NEED"; fi
  done <<<"$QUOTAS"
else
  warn "fargate quotas" "could not read service quotas"
fi

# 5. Drift (only if the env root is initialised)
if [ -d "$ROOT/infra/envs/$ENV/.terraform" ]; then
  terraform -chdir="$ROOT/infra/envs/$ENV" plan -detailed-exitcode -lock=false -input=false >/dev/null 2>&1
  case $? in
    0) ok "terraform drift ($ENV)" "none" ;;
    2) warn "terraform drift ($ENV)" "plan has changes - review with make plan" ;;
    *) warn "terraform drift ($ENV)" "plan errored" ;;
  esac
else
  row "terraform drift ($ENV)" "env not initialised" "SKIP"
fi

# 6. Cost guard: nothing left running, nothing left queued
CLUSTER="$PROJECT-$ENV"
if aws ecs describe-clusters --clusters "$CLUSTER" --query 'clusters[?status==`ACTIVE`].clusterName' --output text 2>/dev/null | grep -q "$CLUSTER"; then
  for svc in $(aws ecs list-services --cluster "$CLUSTER" --query 'serviceArns[]' --output text 2>/dev/null); do
    d="$(aws ecs describe-services --cluster "$CLUSTER" --services "$svc" --query 'services[0].desiredCount' --output text)"
    [ "$d" = "0" ] && ok "service ${svc##*/}" "desired 0" || warn "service ${svc##*/}" "desired $d (cost!)"
  done
else
  row "ecs cluster $CLUSTER" "not created yet" "SKIP"
fi
for q in $(aws sqs list-queues --queue-name-prefix "$PROJECT-$ENV-" --query 'QueueUrls[]' --output text 2>/dev/null); do
  [ "$q" = "None" ] && continue
  n="$(aws sqs get-queue-attributes --queue-url "$q" --attribute-names ApproximateNumberOfMessages \
    --query 'Attributes.ApproximateNumberOfMessages' --output text)"
  [ "$n" = "0" ] && ok "queue ${q##*/}" "empty" || warn "queue ${q##*/}" "$n messages waiting"
done

echo
NEXT="$(grep -m1 -E '^- \[ \] [0-9]' "$ROOT/PROGRESS.md" | sed 's/^- \[ \] //')"
echo "Preflight passed. Next unchecked task: ${NEXT:-none}"
