#!/usr/bin/env bash
# Canary release of the upload API (ADR-026): update code -> publish version -> CodeDeploy shifts alias traffic
# 10 % for 5 minutes, then 100 %, rolling back automatically on the api-5xx-rate / api-lambda-errors alarms.
# Called by .github/workflows/deploy-lambdas.yml (and usable by hand with AWS credentials).
#
#   deploy.sh --function F --alias live --app A --group G --zip dist/upload-api.zip [--expect-rollback]
#             [--description TEXT] [--poll-s 15] [--timeout-s 1500]
#
# Prints one JSON result on stdout (progress goes to stderr) and appends a table to $GITHUB_STEP_SUMMARY.
# Exit 0 = the deployment ended as expected: Succeeded normally, or (--expect-rollback, the FAULT_MODE=api_5xx
# rehearsal) stopped/failed AND rolled back with the alias back on the previous version.
set -euo pipefail

function_name="" alias_name="" app="" group="" zip_path="" description="upload-api" expect_rollback=false
poll_s=15 timeout_s=1500
while [ $# -gt 0 ]; do
  case "$1" in
    --function) function_name="${2:?}"; shift 2 ;;
    --alias) alias_name="${2:?}"; shift 2 ;;
    --app) app="${2:?}"; shift 2 ;;
    --group) group="${2:?}"; shift 2 ;;
    --zip) zip_path="${2:?}"; shift 2 ;;
    --description) description="${2:?}"; shift 2 ;;
    --poll-s) poll_s="${2:?}"; shift 2 ;;
    --timeout-s) timeout_s="${2:?}"; shift 2 ;;
    --expect-rollback) expect_rollback=true; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
for v in function_name alias_name app group zip_path; do
  [ -n "${!v}" ] || { echo "missing --${v//_/-}" >&2; exit 2; }
done
[ -f "$zip_path" ] || { echo "no such package: $zip_path" >&2; exit 2; }
description="${description:0:250}"

log() { printf '%s %s\n' "$(date -u +%H:%M:%S)" "$*" >&2; }
alias_json() { aws lambda get-alias --function-name "$function_name" --name "$alias_name" --output json; }
deployment() { aws deploy get-deployment --deployment-id "$1" --query deploymentInfo --output json; }

current="$(alias_json | jq -r .FunctionVersion)"
if alias_json | jq -e '.RoutingConfig.AdditionalVersionWeights | length > 0' >/dev/null 2>&1; then
  echo "alias $alias_name is mid-shift (a deployment is in flight); refusing to start another" >&2
  exit 1
fi
log "alias $alias_name serves version $current"

update="$(aws lambda update-function-code --function-name "$function_name" --zip-file "fileb://$zip_path" \
  --architectures arm64 --output json)"
code_sha="$(jq -r .CodeSha256 <<<"$update")"
aws lambda wait function-updated --function-name "$function_name"
target="$(aws lambda publish-version --function-name "$function_name" --code-sha256 "$code_sha" \
  --description "$description" --query Version --output text)"
log "published version $target (code sha256 $code_sha)"

result() { # result <status> <deployment_id> <rollback_id> <rollback_status> <alias_after> <ok> <note>
  jq -n --arg fn "$function_name" --arg alias "$alias_name" --arg cur "$current" --arg tgt "$target" \
    --arg status "$1" --arg dep "$2" --arg rb "$3" --arg rbs "$4" --arg after "$5" --argjson ok "$6" --arg note "$7" \
    --arg start "${started_at:-}" --arg end "${ended_at:-}" --argjson expect "$expect_rollback" \
    '{function:$fn, alias:$alias, previous_version:$cur, target_version:$tgt, deployment_id:$dep, status:$status,
      rollback_deployment_id:$rb, rollback_status:$rbs, alias_version_after:$after, expected_rollback:$expect,
      created_at:$start, finished_at:$end, ok:$ok, note:$note}'
}
summary() {
  [ -n "${GITHUB_STEP_SUMMARY:-}" ] || return 0
  jq -r --arg group "$group" '"## Upload API deploy · strategy **canary** (ADR-026)
CodeDeploy `LambdaCanary10Percent5Minutes` · alarms api-5xx-rate, api-lambda-errors · auto-rollback on failure/alarm

| | |
|---|---|
| function | `\(.function)` alias `\(.alias)` |
| version | `\(.previous_version)` -> `\(.target_version)` |
| deployment | `\(.deployment_id)` in group `\($group)` |
| result | **\(.status)**\(if .rollback_deployment_id != "" then " · rollback `\(.rollback_deployment_id)` \(.rollback_status)" else "" end) |
| alias after | version `\(.alias_version_after)` |
| started / finished (UTC) | \(.created_at) / \(.finished_at) |
| expected rollback (rehearsal) | \(.expected_rollback) |
| verdict | \(if .ok then "OK" else "FAILED" end): \(.note) |"' <<<"$1" >> "$GITHUB_STEP_SUMMARY"
}
finish() { # finish <json>
  printf '%s\n' "$1"
  summary "$1"
  jq -e .ok >/dev/null <<<"$1"
}

if [ "$target" = "$current" ]; then
  log "version $target is already live: nothing to deploy"
  finish "$(result Skipped "" "" "" "$current" true "same code as the live version, no deployment needed")"
  exit
fi

appspec="$(jq -cn --arg fn "$function_name" --arg alias "$alias_name" --arg cur "$current" --arg tgt "$target" \
  '{version:"0.0", Resources:[{myLambdaFunction:{Type:"AWS::Lambda::Function",
    Properties:{Name:$fn, Alias:$alias, CurrentVersion:$cur, TargetVersion:$tgt}}}]}')"
revision="$(jq -cn --arg c "$appspec" '{revisionType:"AppSpecContent", appSpecContent:{content:$c}}')"
started_at="$(date -u +%FT%TZ)"
deployment_id="$(aws deploy create-deployment --application-name "$app" --deployment-group-name "$group" \
  --revision "$revision" --description "$description" --query deploymentId --output text)"
log "deployment $deployment_id: $current -> $target (canary 10 % for 5 minutes)"

status="" waited=0 last=""
while :; do
  status="$(deployment "$deployment_id" | jq -r .status)"
  [ "$status" = "$last" ] || { log "deployment $deployment_id: $status"; last="$status"; }
  case "$status" in Succeeded | Failed | Stopped) break ;; esac
  if [ "$waited" -ge "$timeout_s" ]; then
    ended_at="$(date -u +%FT%TZ)"
    finish "$(result "$status" "$deployment_id" "" "" "$(alias_json | jq -r .FunctionVersion)" false "timed out after ${timeout_s}s")" || exit 1
  fi
  sleep "$poll_s"
  waited=$((waited + poll_s))
done

# After an alarm or a failure CodeDeploy starts a second deployment that moves the alias back.
rollback_id="" rollback_status=""
if [ "$status" != Succeeded ]; then
  for _ in $(seq 24); do
    rollback_id="$(deployment "$deployment_id" | jq -r '.rollbackInfo.rollbackDeploymentId // ""')"
    if [ -n "$rollback_id" ]; then
      rollback_status="$(deployment "$rollback_id" | jq -r .status)"
      case "$rollback_status" in Succeeded | Failed | Stopped) break ;; esac
    fi
    sleep 5
  done
  log "rollback deployment: ${rollback_id:-none} ${rollback_status}"
fi
ended_at="$(date -u +%FT%TZ)"

alias_now="$(alias_json)"
after="$(jq -r .FunctionVersion <<<"$alias_now")"
shifted="$(jq -r '(.RoutingConfig.AdditionalVersionWeights // {}) | length' <<<"$alias_now")"

ok=false note=""
if [ "$expect_rollback" = true ]; then
  if [ "$status" = Succeeded ]; then
    note="the faulty build was PROMOTED: the alarms did not roll it back"
  elif [ "$rollback_status" = Succeeded ] && [ "$after" = "$current" ] && [ "$shifted" = 0 ]; then
    ok=true note="rolled back automatically; alias $alias_name is back on version $current"
  else
    note="deployment $status but the alias is not cleanly back on $current (now $after, shifted=$shifted)"
  fi
else
  if [ "$status" = Succeeded ] && [ "$after" = "$target" ] && [ "$shifted" = 0 ]; then
    ok=true note="alias $alias_name serves version $target at 100 %"
  elif [ "$status" = Succeeded ]; then
    note="deployment succeeded but alias is on $after (shifted=$shifted)"
  else
    note="deployment $status; rollback ${rollback_status:-not started}; alias now on $after"
  fi
fi
finish "$(result "$status" "$deployment_id" "$rollback_id" "$rollback_status" "$after" "$ok" "$note")" || exit 1
