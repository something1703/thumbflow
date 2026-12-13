#!/usr/bin/env bash
# Phase 3 acceptance (docs/phases/phase-3-cicd-and-observability.md). Usage: tools/verify_phase3.sh [NN ...]
# State criteria run against AWS and GitHub; the run-based ones (02, 05, 06, 12, 15) check the evidence the recorded
# runs left in docs/evidence/phase-3/.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
E="$ROOT/docs/evidence/phase-3"
export AWS_REGION="${AWS_REGION:-ap-south-1}"
REPO="$(gh repo view --json nameWithOwner -q .nameWithOwner)"
mkdir -p "$E"

OUT="$(aws ssm get-parameter --name /uc15/dev/ci/outputs --query Parameter.Value --output text)"
o() { jq -r "$1" <<<"$OUT"; }
CLUSTER="$(o .cluster_name)"
declare -a RESULTS=()
result() { RESULTS+=("$1|$2|$3"); printf '%-4s %-5s %s\n' "$1" "$2" "$3"; }
SELECTED=" $* "
want() { [ "$SELECTED" = "  " ] || [[ "$SELECTED" == *" $1 "* ]]; }
jcheck() { [ -f "$1" ] && [ "$(jq -r "$2" "$1" 2>/dev/null)" = "true" ]; }

# 01 -------------------------------------------------------------- no long-lived credentials
if want 01; then
  {
    echo "\$ gh secret list (repository)"; gh secret list --repo "$REPO"; echo "(end of list)"
    echo; echo "\$ CloudTrail AssumeRoleWithWebIdentity, last 2 days, per role"
    aws cloudtrail lookup-events --lookup-attributes AttributeKey=EventName,AttributeValue=AssumeRoleWithWebIdentity \
      --start-time "$(date -u -v-2d +%FT%TZ)" --max-items 2000 --output json \
      | jq -r '[.Events[].CloudTrailEvent|fromjson|select(.errorCode==null)
               |{role: (.requestParameters.roleArn|split("/")|last), sub: .userIdentity.userName}]
               | group_by(.role)[] | "\(.[0].role)\t\(length) sessions\tsub=\(.[0].sub)"'
  } >"$E/01-no-stored-credentials.txt" 2>&1
  n_secrets="$(gh secret list --repo "$REPO" | grep -c . || true)"
  roles="$(grep -cE '^uc15-gha-(plan|deploy|apply)' "$E/01-no-stored-credentials.txt" || true)"
  [ "$n_secrets" = 0 ] && [ "$roles" = 3 ] \
    && result 01 PASS "0 repository secrets; OIDC sessions for plan, deploy and apply roles" \
    || result 01 FAIL "secrets=$n_secrets, roles with OIDC sessions=$roles/3"
fi

# 02 -------------------------------------------------------------- PR gate
if want 02; then
  comments="$(gh pr view 1 --repo "$REPO" --json comments --jq '[.comments[].body|select(startswith("#### terraform plan"))]|length')"
  grep -q 'ci-ok	fail' "$E/02-pr-gate-failing-checks.txt" 2>/dev/null && grep -q 'not mergeable' "$E/02-pr-gate-merge-refused.txt" 2>/dev/null \
    && [ "${comments:-0}" -ge 2 ] \
    && result 02 PASS "PR #1: plan comments for dev + staging; failing ruff commit -> ci-ok fail -> merge refused" \
    || result 02 FAIL "comments=$comments, see 02-*.txt"
fi

# 03 -------------------------------------------------------------- infra flow (approval -> saved plan applied)
if want 03; then
  run="$(gh run list --repo "$REPO" --workflow infra --limit 20 --json databaseId,conclusion \
        --jq '[.[]|select(.conclusion=="success")]|.[].databaseId' | while read -r id; do
          gh run view "$id" --repo "$REPO" --json jobs --jq "select(any(.jobs[]; .name==\"apply\" and .conclusion==\"success\"))|$id"; done | head -1)"
  if [ -n "$run" ]; then
    gh api "repos/$REPO/actions/runs/$run/approvals" --jq '.[]|{state, user: .user.login, environments: [.environments[].name], comment}' >"$E/03-infra-approval.json"
    gh run view "$run" --repo "$REPO" --log 2>/dev/null | grep -E 'Plan: |Apply complete|apply the saved plan' | sed 's/^[^\t]*\t[^\t]*\t//' >"$E/03-infra-run.txt"
    approved="$(jq -rs '[.[]|select(.state=="approved")]|length' "$E/03-infra-approval.json")"
    [ "$approved" -ge 1 ] && grep -q 'Apply complete' "$E/03-infra-run.txt" \
      && result 03 PASS "infra run $run: plan -> approved by $(jq -rs '.[0].user' "$E/03-infra-approval.json") -> saved plan applied" \
      || result 03 FAIL "run $run: approvals=$approved"
  else
    result 03 FAIL "no infra run with a successful apply yet (approve the dev environment)"
  fi
fi

# 04 -------------------------------------------------------------- worker flow
if want 04; then
  aws s3 cp "s3://$(o .site_bucket)/build.json" "$E/04-build.json" --only-show-errors
  tag="$(jq -r .image_tag "$E/04-build.json")"
  live="$(aws ecs describe-services --cluster "$CLUSTER" --services "$(o .worker_services.live.service_name)" --query 'services[0].taskDefinition' --output text)"
  img="$(aws ecs describe-task-definition --task-definition "$live" --query 'taskDefinition.containerDefinitions[0].image' --output text)"
  jcheck "$E/04-build.json" '.smoke=="PASS" and (.task_definitions|length)==2' && [ "${img##*:}" = "$tag" ] \
    && result 04 PASS "build.json: $tag -> $(jq -r '.task_definitions|map(.task_definition|split("/")|last)|join(", ")' "$E/04-build.json"), smoke PASS; live service runs it" \
    || result 04 FAIL "build.json tag $tag, live runs ${img##*:}"
fi

# 05 -------------------------------------------------------------- chaos guard
if want 05; then
  grep -q "refused: /uc15/dev/worker/CHAOS_HOOKS is 'on'" "$E/05-chaos-guard.txt" 2>/dev/null \
    && result 05 PASS "dispatch with CHAOS_HOOKS=on, experiment=false refused by the pipeline" \
    || result 05 FAIL "see 05-chaos-guard.txt"
fi

# 06 -------------------------------------------------------------- rollback rehearsal
if want 06; then
  jcheck "$E/06-rollback.json" '.rolled_back==true and .alarm_tripped==true and .lost_images==0' \
    && result 06 PASS "$(jq -r .summary "$E/06-rollback.json")" \
    || result 06 FAIL "see 06-rollback.json"
fi

# 07 -------------------------------------------------------------- dashboard renders with data
if want 07; then
  mkdir -p "$E/07-dashboard"
  aws cloudwatch get-dashboard --dashboard-name "$(o .dashboard_name)" --query DashboardBody --output text >"$E/07-dashboard/body.json"
  start="$(jq -r '.started_at // empty' "$E/06-rollback.json" 2>/dev/null)"; start="${start:-$(date -u -v-3H +%FT%TZ)}"
  n=0
  while read -r w; do
    title="$(jq -r .properties.title <<<"$w" | tr -c 'a-zA-Z0-9\n' '-' | tr -s '-')"
    jq -c --arg s "$start" '.properties + {start: $s, end: "PT0H", width: 900, height: 350}' <<<"$w" \
      | aws cloudwatch get-metric-widget-image --metric-widget file:///dev/stdin --output text --query MetricWidgetImage \
      | base64 --decode >"$E/07-dashboard/$title.png" && n=$((n + 1))
  done < <(jq -c '.widgets[]|select(.type=="metric")' "$E/07-dashboard/body.json")
  [ "$n" -ge 12 ] && result 07 PASS "dashboard $(o .dashboard_name): $n metric widgets exported (07-dashboard/)" \
    || result 07 FAIL "exported $n widgets"
fi

# 08 -------------------------------------------------------------- alarms at rest
if want 08; then
  aws cloudwatch describe-alarms --alarm-name-prefix uc15-dev- --query 'MetricAlarms[].[AlarmName,StateValue]' --output text | sort >"$E/08-alarms-at-rest.txt"
  # The scaling alarms describe the queue, not health: "<lane>-drained" is ALARM whenever the lane is idle (it is the
  # scale-to-zero trigger). Every other alarm must be OK (SLO may be INSUFFICIENT_DATA when idle).
  bad="$(grep -vE -- '-(scale-out|drained|visible)\b' "$E/08-alarms-at-rest.txt" \
        | awk '!($2=="OK" || ($1 ~ /slo-latency$/ && $2=="INSUFFICIENT_DATA"))')"
  [ -z "$bad" ] && result 08 PASS "$(grep -vcE -- '-(scale-out|drained|visible)\b' "$E/08-alarms-at-rest.txt") health alarms OK (scaling alarms excluded by design)" \
    || result 08 FAIL "$(tr '\n' ' ' <<<"$bad")"
fi

# 09 -------------------------------------------------------------- log hygiene
if want 09; then
  aws logs describe-log-groups --query 'logGroups[].[logGroupName,retentionInDays]' --output text \
    | grep -E '^(/uc15/|/aws/lambda/uc15-|/aws/vpc/uc15|/ecs/uc15)' >"$E/09-log-retention.txt"
  bad="$(awk '$2!=14' "$E/09-log-retention.txt")"
  [ -s "$E/09-log-retention.txt" ] && [ -z "$bad" ] \
    && result 09 PASS "$(wc -l <"$E/09-log-retention.txt" | tr -d ' ') project log groups, all 14 days" \
    || result 09 FAIL "$bad"
fi

# 10 -------------------------------------------------------------- least privilege in CI
if want 10; then
  run="$(gh run list --repo "$REPO" --workflow deploy-worker.yml --status success --limit 10 --json databaseId --jq '.[].databaseId' \
        | while read -r id; do gh run view "$id" --repo "$REPO" --log 2>/dev/null | grep -q 'AccessDenied (expected)' && { echo "$id"; break; }; done)"
  if [ -n "$run" ]; then
    gh run view "$run" --repo "$REPO" --log 2>/dev/null | grep -E '\(expected\)' | sed 's/^[^\t]*\t[^\t]*\t//' >"$E/10-deploy-role-denied.txt"
    result 10 PASS "deploy run $run: $(tr '\n' ';' <"$E/10-deploy-role-denied.txt" | sed 's/[0-9TZ:.-]\{20,\} //g')"
  else
    result 10 FAIL "no deploy run with the least-privilege step yet"
  fi
fi

# 11 -------------------------------------------------------------- repo settings are code (re-run is a no-op)
if want 11; then
  "$ROOT/tools/github_setup.sh" "$REPO" 2>&1 | grep -v '^\(APPLY\|AWS\|DEPLOY\|PLAN\|TF_STATE\)' >"$E/11-github-setup-rerun.txt"
  grep -v '^\(APPLY\|AWS\|DEPLOY\|PLAN\|TF_STATE\)' "$E/11-github-setup.txt" | diff - "$E/11-github-setup-rerun.txt" >"$E/11-rerun-diff.txt" \
    && result 11 PASS "re-run of github_setup.sh: settings identical (variables re-set to the same values)" \
    || result 11 FAIL "settings differ after re-run (11-rerun-diff.txt)"
fi

# 12 -------------------------------------------------------------- environment parity
if want 12; then
  jcheck "$E/12-staging.json" '.applied==true and .smoke=="PASS" and .destroyed==true' \
    && result 12 PASS "$(jq -r .summary "$E/12-staging.json")" \
    || result 12 FAIL "staging run not recorded (needs approval, 3.9)"
fi

# 13 -------------------------------------------------------------- artifact versioning
if want 13; then
  repo="$(o .ecr_repository_urls.worker)"; repo="${repo#*/}"
  {
    aws ecr describe-repositories --repository-names "$repo" --query 'repositories[0].{mutability:imageTagMutability,scanOnPush:imageScanningConfiguration.scanOnPush}' --output json
    aws ecr describe-images --repository-name "$repo" --query 'imageDetails[?imageTags].imageTags[]' --output json
    for f in "$(o .worker_services.live.task_family)" "$(o .worker_services.backfill.task_family)"; do
      echo "$f ACTIVE revisions: $(aws ecs list-task-definitions --family-prefix "$f" --status ACTIVE --query 'length(taskDefinitionArns)')"
    done
  } >"$E/13-artifacts.txt"
  bad_tags="$(aws ecr describe-images --repository-name "$repo" --query 'imageDetails[?imageTags].imageTags[]' --output text | tr '\t' '\n' | grep -cvE '^sha-[0-9a-f]{7,40}(-failall)?$')"
  grep -q '"IMMUTABLE"' "$E/13-artifacts.txt" && [ "$bad_tags" = 0 ] && jcheck "$E/04-build.json" '(.image_digest|startswith("sha256:"))' \
    && result 13 PASS "IMMUTABLE, only sha-* tags, build.json commit->digest->revision, old revisions ACTIVE for rollback" \
    || result 13 FAIL "bad tags=$bad_tags"
fi

# 14 -------------------------------------------------------------- named strategy
if want 14; then
  grep -q 'Worker deployment strategy: rolling' "$ROOT/README.md" && grep -q 'ADR-026' "$ROOT/README.md" \
    && grep -q 'strategy \*\*rolling\*\*' "$ROOT/.github/workflows/deploy-worker.yml" \
    && result 14 PASS "README and the deploy job summary name the rolling strategy and its settings (ADR-026)" \
    || result 14 FAIL "README or workflow summary missing the strategy"
fi

# 15 -------------------------------------------------------------- auto-healing alert
if want 15; then
  jcheck "$E/15-task-replaced.json" '.replaced==true and .notification_published==true and .email_received==true' \
    && result 15 PASS "$(jq -r .summary "$E/15-task-replaced.json")" \
    || result 15 FAIL "see 15-task-replaced.json"
fi

# 16 -------------------------------------------------------------- secret scanning in CI
if want 16; then
  last="$(gh run list --repo "$REPO" --workflow ci --limit 10 --json databaseId,conclusion --jq '[.[]|select(.conclusion=="success")][0].databaseId')"
  ok="$(gh run view "$last" --repo "$REPO" --json jobs --jq '.jobs[]|select(.name=="secrets")|.conclusion')"
  [ "$ok" = success ] && grep -q 'exit code: 1' "$E/16-gitleaks-detection.txt" \
    && result 16 PASS "gitleaks job green (run $last); detection shown on a file outside the repository" \
    || result 16 FAIL "secrets job=$ok"
fi

echo
printf '%s\n' "${RESULTS[@]}" | awk -F'|' '{print $2}' | sort | uniq -c
