#!/usr/bin/env bash
# Phase 2 acceptance (docs/phases/phase-2-worker-and-scaling.md). Usage: tools/verify_phase2.sh [NN ...]
# Static and state criteria run here against real AWS; the run-based ones (03-09, 15, 16) check the evidence the
# recorded runs left in docs/evidence/phase-2/ (smoke, failures, drain, scaling, auto-healing).
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
E="$ROOT/docs/evidence/phase-2"
TFDEV="terraform -chdir=$ROOT/infra/envs/dev"
export AWS_REGION="${AWS_REGION:-ap-south-1}"
mkdir -p "$E"

OUT="$($TFDEV output -json stack)"
o() { jq -r "$1" <<<"$OUT"; }
CLUSTER="$(o .cluster_name)"
LIVE_SVC="$(o .worker_services.live.service_name)"
BF_SVC="$(o .worker_services.backfill.service_name)"
declare -a RESULTS=()
result() { RESULTS+=("$1|$2|$3"); printf '%-4s %-5s %s\n' "$1" "$2" "$3"; }
SELECTED=" $* "
want() { [ "$SELECTED" = "  " ] || [[ "$SELECTED" == *" $1 "* ]]; }
jcheck() { # file jq-expression -> 0 if the expression is true
  [ -f "$1" ] && [ "$(jq -r "$2" "$1" 2>/dev/null)" = "true" ]
}
live_td() { aws ecs describe-services --cluster "$CLUSTER" --services "$LIVE_SVC" --query 'services[0].taskDefinition' --output text; }

# 01 -------------------------------------------------------------- code quality
if want 01; then
  (cd "$ROOT" && make lint-py test-py) >"$E/01-code-quality.txt" 2>&1
  rc=$?; echo "exit code: $rc" >>"$E/01-code-quality.txt"
  cov="$(grep -Eo 'Total coverage: [0-9.]+%' "$E/01-code-quality.txt" | tail -1)"
  [ $rc -eq 0 ] && result 01 PASS "ruff, ruff format, mypy --strict, pytest ($cov)" || result 01 FAIL "exit $rc"
fi

# 02 -------------------------------------------------------------- image correctness
if want 02; then
  IMAGE="$(aws ecs describe-task-definition --task-definition "$(live_td)" --query 'taskDefinition.containerDefinitions[0].image' --output text)"
  REGISTRY="${IMAGE%%/*}"
  aws ecr get-login-password | docker login --username AWS --password-stdin "$REGISTRY" >/dev/null 2>&1
  {
    echo "## deployed image: $IMAGE"
    docker buildx imagetools inspect "$IMAGE"
    echo "## uid inside the image"
    docker run --rm --platform linux/arm64 --entrypoint id "$IMAGE" -u
    echo "## libvips via pyvips"
    docker run --rm --platform linux/arm64 --entrypoint python "$IMAGE" -c \
      'import pyvips; print("pyvips", pyvips.__version__, "libvips", pyvips.version(0), pyvips.version(1), pyvips.version(2), sep=".")'
  } >"$E/02-image.txt" 2>&1
  uid="$(sed -n '/^## uid/{n;p;}' "$E/02-image.txt")"
  if grep -q 'linux/arm64' "$E/02-image.txt" && [ -n "$uid" ] && [ "$uid" != "0" ] && grep -q '^pyvips' "$E/02-image.txt"; then
    result 02 PASS "linux/arm64, uid $uid, $(grep '^pyvips' "$E/02-image.txt")"
  else result 02 FAIL "see 02-image.txt"; fi
fi

# 03/04 ------------------------------------------------------------ end-to-end + metadata stripped (recorded smoke)
SMOKE="$E/11-smoke.json"
if want 03; then
  if jcheck "$SMOKE" '.result=="PASS" and .item.status=="DONE" and .item.worker_arch=="arm64" and (.item.worker_capacity|length>0)
      and ([.item|keys[]|select(startswith("t_"))]|length>=5)'; then
    result 03 PASS "smoke from 0 tasks: DONE, $(jq -r '[.item|keys[]|select(startswith("t_"))]|join(",")' "$SMOKE"), arm64, $(jq -r .item.worker_capacity "$SMOKE")"
  else result 03 FAIL "see $SMOKE"; fi
fi
if want 04; then
  jcheck "$SMOKE" '.item.had_gps==true and (.exiftool_gps_or_exif_lines_in_md_jpg|length==0)' \
    && result 04 PASS "input had_gps=true; exiftool finds no GPS/EXIF in md.jpg" || result 04 FAIL "see $SMOKE"
fi

# 05 -------------------------------------------------------------- idempotency (+ Duplicate metric)
if want 05; then
  F="$E/12b-duplicate.json"
  DUP="$(aws cloudwatch get-metric-statistics --namespace UC15/Pipeline --metric-name Processed \
    --dimensions Name=Lane,Value=live Name=Outcome,Value=Duplicate --start-time "$(date -u -v-3d +%FT%TZ)" \
    --end-time "$(date -u +%FT%TZ)" --period 259200 --statistics Sum --query 'Datapoints[0].Sum' --output text)"
  echo "UC15/Pipeline Processed{Lane=live,Outcome=Duplicate} sum over 3 days: $DUP" >"$E/05-duplicate-metric.txt"
  if jcheck "$F" '.result=="PASS" and .unchanged==true' && [ "$DUP" != "None" ]; then
    result 05 PASS "duplicate log + Outcome=Duplicate metric ($DUP); LastModified unchanged"
  else result 05 FAIL "see $F, 05-duplicate-metric.txt"; fi
fi

# 06 -------------------------------------------------------------- rejections
if want 06; then
  F="$E/12a-bad-inputs.json"
  jcheck "$F" '.result=="PASS"' \
    && result 06 PASS "$(jq -r '[.inputs[]|.reason_code]|join(", ")' "$F"); queue + DLQ empty" || result 06 FAIL "see $F"
fi

# 07 -------------------------------------------------------------- DLQ path
if want 07; then
  F="$E/12c-dlq.json"
  jcheck "$F" '.result=="PASS"' && result 07 PASS "$(jq -r .summary "$F")" || result 07 FAIL "see $F"
fi

# 08 -------------------------------------------------------------- graceful drain
if want 08; then
  F="$E/12d-drain.json"
  jcheck "$F" '.result=="PASS"' && result 08 PASS "$(jq -r .summary "$F")" || result 08 FAIL "see $F"
fi

# 09/15 ------------------------------------------------------------ scaling 0 -> N -> 0, both AZs
if want 09; then
  F="$E/13-scaling.json"
  jcheck "$F" '.result=="PASS"' && result 09 PASS "$(jq -r .summary "$F")" || result 09 FAIL "see $F"
fi
if want 15; then
  F="$E/13-scaling.json"
  jcheck "$F" '(.azs|length)>=2' && result 15 PASS "tasks in $(jq -r '.azs|join(" and ")' "$F")" || result 15 FAIL "see $F"
fi

# 10 -------------------------------------------------------------- CI owns the revision, Terraform does not fight it
if want 10; then
  $TFDEV plan -detailed-exitcode -no-color -input=false >"$E/10-plan-after-deploy.txt" 2>&1
  rc=$?; { echo "exit code: $rc"; echo "live service runs: $(live_td)"; } >>"$E/10-plan-after-deploy.txt"
  [ $rc -eq 0 ] && result 10 PASS "plan clean while service runs $(live_td | sed 's#.*/##')" || result 10 FAIL "plan exit $rc"
fi

# 11 -------------------------------------------------------------- least privilege (Access Analyzer)
if want 11; then
  : >"$E/11-least-privilege.txt"; bad=0
  for lane in live backfill; do
    for kind in task execution; do
      role="$(o ".worker_services.$lane.${kind}_role_arn" | sed 's#.*/##')"
      pol="$(aws iam list-role-policies --role-name "$role" --query 'PolicyNames[0]' --output text)"
      doc="$(aws iam get-role-policy --role-name "$role" --policy-name "$pol" --query PolicyDocument --output json)"
      findings="$(aws accessanalyzer validate-policy --policy-type IDENTITY_POLICY --policy-document "$doc" --query 'findings' --output json)"
      { echo "## $role / $pol"; echo "$doc"; echo "## validate-policy findings"; echo "$findings"; echo; } >>"$E/11-least-privilege.txt"
      n="$(jq '[.[]|select(.findingType=="ERROR" or .findingType=="SECURITY_WARNING")]|length' <<<"$findings")"
      bad=$((bad + n))
    done
  done
  [ $bad -eq 0 ] && result 11 PASS "4 inline policies, 0 errors / security warnings" || result 11 FAIL "$bad findings"
fi

# 12 -------------------------------------------------------------- idle cost
if want 12; then
  (cd "$ROOT" && make --no-print-directory status) >"$E/12-idle-status.txt" 2>&1
  counts="$(aws ecs describe-services --cluster "$CLUSTER" --services "$LIVE_SVC" "$BF_SVC" --query 'services[].[desiredCount,runningCount]' --output text | tr -s '\t\n' ' ')"
  q="$(for u in $(o '.queue_urls[]') $(o '.dlq_urls[]'); do aws sqs get-queue-attributes --queue-url "$u" --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible --query 'Attributes.[ApproximateNumberOfMessages,ApproximateNumberOfMessagesNotVisible]' --output text; done | tr -s '\t\n' ' ')"
  echo "desired/running: $counts | queues visible/in-flight: $q" >>"$E/12-idle-status.txt"
  [[ "$counts" =~ ^(0\ )+$ ]] && [[ "$q" =~ ^(0\ )+$ ]] \
    && result 12 PASS "both services 0/0, all queues and DLQs empty" || result 12 FAIL "$counts | $q"
fi

# 13 -------------------------------------------------------------- config from Parameter Store
if want 13; then
  aws ecs describe-task-definition --task-definition "$(live_td)" \
    --query 'taskDefinition.containerDefinitions[0].{environment:environment,secrets:secrets}' --output json >"$E/13-task-definition-config.json"
  envs="$(jq -r '[.environment[].name]|sort|join(",")' "$E/13-task-definition-config.json")"
  outside="$(jq '[.secrets[]|select(.valueFrom|test(":parameter/uc15/dev/worker/")|not)]|length' "$E/13-task-definition-config.json")"
  nsec="$(jq '.secrets|length' "$E/13-task-definition-config.json")"
  if [ "$envs" = "AWS_REGION,LANE" ] && [ "$outside" = 0 ] && grep -q 'WORKER_CONCURRENCY=3' "$E/10-config-without-rebuild.txt"; then
    result 13 PASS "$nsec secrets under /uc15/dev/worker/, env only $envs; demo 2->3 same digest"
  else result 13 FAIL "env=$envs outside=$outside"; fi
fi

# 14 -------------------------------------------------------------- encrypted data works (CloudTrail kms:Decrypt via S3)
if want 14; then
  # Paginate: Logs Insights / log reads add many KMS events of their own. S3 calls KMS with the caller's forward
  # access session, so CloudTrail shows invokedBy fas.s3.amazonaws.com and the worker task role as the identity.
  aws cloudtrail lookup-events --lookup-attributes AttributeKey=EventSource,AttributeValue=kms.amazonaws.com \
    --start-time "$(date -u -v-1d +%FT%TZ)" --max-items 5000 --output json \
    | jq '[.Events[].CloudTrailEvent|fromjson|select((.userIdentity.arn // "")|test("worker-(live|backfill)-task"))
           |{eventTime, eventName, role: .userIdentity.sessionContext.sessionIssuer.userName, invokedBy: .userIdentity.invokedBy,
             context: ((.requestParameters.encryptionContext // {})|keys), key: .resources[0].ARN}]' >"$E/14-kms-decrypt-cloudtrail.json"
  n_s3="$(jq '[.[]|select(.eventName=="Decrypt" and (.invokedBy|test("s3.amazonaws.com$")))]|length' "$E/14-kms-decrypt-cloudtrail.json")"
  n_ddb="$(jq '[.[]|select(.invokedBy=="dynamodb.amazonaws.com")]|length' "$E/14-kms-decrypt-cloudtrail.json")"
  [ "${n_s3:-0}" -gt 0 ] && [ "${n_ddb:-0}" -gt 0 ] && jcheck "$SMOKE" '.result=="PASS"' \
    && result 14 PASS "worker task role: $n_s3 kms:Decrypt via S3 (fas.s3), $n_ddb via DynamoDB; smoke PASS on SSE-KMS data" \
    || result 14 FAIL "s3=$n_s3 dynamodb=$n_ddb (see 14-kms-decrypt-cloudtrail.json)"
fi

# 16 -------------------------------------------------------------- auto-healing
if want 16; then
  F="$E/12e-auto-healing.json"
  jcheck "$F" '.result=="PASS"' && result 16 PASS "$(jq -r .summary "$F")" || result 16 FAIL "see $F"
fi

# 17 -------------------------------------------------------------- rolling strategy
if want 17; then
  aws ecs describe-services --cluster "$CLUSTER" --services "$LIVE_SVC" --query 'services[0].deploymentConfiguration' --output json >"$E/17-deployment-configuration.json"
  if jcheck "$E/17-deployment-configuration.json" '.minimumHealthyPercent==100 and .maximumPercent==200 and .deploymentCircuitBreaker.enable and .deploymentCircuitBreaker.rollback' \
     && grep -q 'has started 1 tasks: (task 054d2be3' "$E/17-rolling-service-events.txt"; then
    result 17 PASS "100/200, circuit breaker + rollback; new tasks started before old stopped (17-rolling-service-events.txt)"
  else result 17 FAIL "see 17-*.json/txt"; fi
fi

printf '%s\n' "${RESULTS[@]}" >"${TMPDIR:-/tmp}/uc15-verify-phase2.results"
fails="$(printf '%s\n' "${RESULTS[@]}" | grep -c '|FAIL|')"
echo "== ${#RESULTS[@]} checked, $fails failed"
[ "$fails" -eq 0 ]
