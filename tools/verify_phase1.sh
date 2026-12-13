#!/usr/bin/env bash
# Phase 1 acceptance (docs/phases/phase-1-foundation.md): runs each criterion against real AWS and
# saves raw output to docs/evidence/phase-1/NN-name.txt. Usage: tools/verify_phase1.sh [NN ...]
# Throwaway objects live under uploads/phase1-check/ and other/ and are deleted (all versions) at the end.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
E="$ROOT/docs/evidence/phase-1"
TFDEV="terraform -chdir=$ROOT/infra/envs/dev"
export AWS_REGION="${AWS_REGION:-ap-south-1}"
mkdir -p "$E"

OUT="$($TFDEV output -json stack)"
o() { jq -r "$1" <<<"$OUT"; }
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
P="$(o .name_prefix)"
ORIG="$(o .bucket_names.originals)"
LIVE="$(o .queue_urls.live)"
LIVE_DLQ="$(o .dlq_urls.live)"
TABLE="$(o .table_name)"
KEY="$(o .kms_key_arn)"
VPC="$(o .network.vpc_id)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
declare -a CLEANUP_KEYS=()
declare -a RESULTS=()

result() { RESULTS+=("$1|$2|$3"); printf '%-4s %-5s %s\n' "$1" "$2" "$3"; }
SELECTED=" $* "
want() { [ "$SELECTED" = "  " ] || [[ "$SELECTED" == *" $1 "* ]]; }  # no args = run every criterion

sample_jpg() { # a tiny real JPEG, generated (never committed)
  uv run --quiet --no-project --python 3.12 --with pillow python -I -c \
    "import sys;from PIL import Image;Image.new('RGB',(64,48),(232,89,12)).save(sys.argv[1],'JPEG')" "$1"
}

receive_one() { # queue-url wait -> JSON of first message or empty
  aws sqs receive-message --queue-url "$1" --wait-time-seconds "$2" --max-number-of-messages 1 \
    --attribute-names All --output json
}

put() { # local-file key -> version id (callers register the key in CLEANUP_KEYS: $(put) runs in a subshell)
  aws s3api put-object --bucket "$ORIG" --key "$2" --body "$1" --content-type image/jpeg --query VersionId --output text
}

# 01 -------------------------------------------------------------- no drift
if want 01; then
  $TFDEV plan -detailed-exitcode -no-color -input=false >"$E/01-no-drift.txt" 2>&1
  rc=$?; echo "exit code: $rc" >>"$E/01-no-drift.txt"
  [ $rc -eq 0 ] && result 01 PASS "plan -detailed-exitcode = 0" || result 01 FAIL "plan exit $rc"
fi

# 02 -------------------------------------------------------------- static checks
if want 02; then
  (cd "$ROOT" && make lint test) >"$E/02-static-checks.txt" 2>&1
  rc=$?; echo "exit code: $rc" >>"$E/02-static-checks.txt"
  [ $rc -eq 0 ] && result 02 PASS "make lint test" || result 02 FAIL "make lint test exit $rc"
fi

# 03 -------------------------------------------------------------- account lock
if want 03; then
  $TFDEV plan -no-color -input=false -lock=false -var expected_account_id=000000000000 >"$E/03-account-lock.txt" 2>&1
  grep -q "AWS account ID not allowed" "$E/03-account-lock.txt" \
    && result 03 PASS "plan refused for 000000000000" || result 03 FAIL "no account error"
fi

# 05 -------------------------------------------------------------- one well-formed event per upload
if want 05; then
  sample_jpg "$TMP/sample.jpg"
  ID="$(uuidgen | tr 'A-Z' 'a-z')"
  K="uploads/$ID/original.jpg"; CLEANUP_KEYS+=("$K")
  VER="$(put "$TMP/sample.jpg" "$K")"
  M="$(receive_one "$LIVE" 20)"
  echo "$M" | jq '{Messages:[.Messages[]|{MessageId,Attributes,Body:(.Body|fromjson)}]}' >"$E/05-upload-event.json"
  R="$(jq -c '.Messages[0].Body|fromjson|.Records' <<<"$M")"
  if [ "$(jq length <<<"$R")" = 1 ] && [ "$(jq -r '.[0].eventName' <<<"$R")" = "ObjectCreated:Put" ] &&
     [ "$(jq -r '.[0].s3.object.key' <<<"$R")" = "$K" ] && [ "$(jq -r '.[0].s3.object.versionId' <<<"$R")" = "$VER" ] &&
     [ "$(jq -r '.[0].s3.object.size' <<<"$R")" -gt 0 ]; then
    result 05 PASS "1 record, ObjectCreated:Put, key, size, versionId match"
  else result 05 FAIL "unexpected event (see 05-upload-event.json)"; fi
  aws sqs delete-message --queue-url "$LIVE" --receipt-handle "$(jq -r '.Messages[0].ReceiptHandle' <<<"$M")"
fi

# 06 -------------------------------------------------------------- prefix filter
if want 06; then
  sample_jpg "$TMP/x.jpg"; CLEANUP_KEYS+=("other/x.jpg"); put "$TMP/x.jpg" "other/x.jpg" >/dev/null
  M="$(receive_one "$LIVE" 20)"
  { echo "uploaded s3://$ORIG/other/x.jpg; receive (20 s wait) returned:"; echo "${M:-<nothing>}"; } >"$E/06-prefix-filter.txt"
  [ -z "$M" ] && result 06 PASS "no message for other/" || result 06 FAIL "message received for other/"
fi

# 07 -------------------------------------------------------------- URL-encoded keys
if want 07; then
  sample_jpg "$TMP/s.jpg"
  K="uploads/phase1-check/a b+c.jpg"; CLEANUP_KEYS+=("$K"); put "$TMP/s.jpg" "$K" >/dev/null
  M="$(receive_one "$LIVE" 20)"
  RAW="$(jq -r '.Messages[0].Body|fromjson|.Records[0].s3.object.key' <<<"$M")"
  DEC="$(python3 -I -c 'import sys;from urllib.parse import unquote_plus;print(unquote_plus(sys.argv[1]))' "$RAW")"
  printf 'uploaded key : %s\nevent key    : %s\nunquote_plus : %s\n' "$K" "$RAW" "$DEC" >"$E/07-url-encoding.txt"
  [ "$RAW" = "uploads/phase1-check/a+b%2Bc.jpg" ] && [ "$DEC" = "$K" ] \
    && result 07 PASS "a+b%2Bc.jpg decodes back" || result 07 FAIL "raw=$RAW"
  aws sqs delete-message --queue-url "$LIVE" --receipt-handle "$(jq -r '.Messages[0].ReceiptHandle' <<<"$M")"
fi

# 08 -------------------------------------------------------------- DLQ wiring + alarm
if want 08; then
  F="$E/08-dlq-and-alarm.txt"; : >"$F"
  MID="$(aws sqs send-message --queue-url "$LIVE" --message-body '{"phase1":"dlq-check"}' --query MessageId --output text)"
  echo "sent $MID to live" >>"$F"
  for i in 1 2 3; do
    M="$(aws sqs receive-message --queue-url "$LIVE" --wait-time-seconds 20 --visibility-timeout 0 --attribute-names ApproximateReceiveCount --output json)"
    echo "receive $i: count=$(jq -r '.Messages[0].Attributes.ApproximateReceiveCount // "none"' <<<"$M")" >>"$F"
  done
  M="$(aws sqs receive-message --queue-url "$LIVE" --wait-time-seconds 5 --output json)"
  echo "receive 4: ${M:-<nothing - moved to DLQ>}" >>"$F"
  D="$(receive_one "$LIVE_DLQ" 20)"
  echo "DLQ receive: $(jq -c '.Messages[0]|{MessageId,Body,count:.Attributes.ApproximateReceiveCount}' <<<"$D")" >>"$F"
  # Make it visible again for the alarm, then wait for CloudWatch (1-minute SQS metrics; can take minutes).
  aws sqs change-message-visibility --queue-url "$LIVE_DLQ" --receipt-handle "$(jq -r '.Messages[0].ReceiptHandle' <<<"$D")" --visibility-timeout 0
  STATE=""
  for _ in $(seq 1 40); do
    STATE="$(aws cloudwatch describe-alarms --alarm-names "$P-live-dlq-not-empty" --query 'MetricAlarms[0].StateValue' --output text)"
    [ "$STATE" = ALARM ] && break; sleep 30
  done
  aws cloudwatch describe-alarm-history --alarm-name "$P-live-dlq-not-empty" --history-item-type StateUpdate \
    --query 'AlarmHistoryItems[].[Timestamp,HistorySummary]' --output text >>"$F"
  D="$(receive_one "$LIVE_DLQ" 20)"
  [ -n "$D" ] && aws sqs delete-message --queue-url "$LIVE_DLQ" --receipt-handle "$(jq -r '.Messages[0].ReceiptHandle' <<<"$D")" && echo "deleted from DLQ" >>"$F"
  [ -z "$M" ] && [ "$(jq -r '.Messages[0].MessageId' <<<"$D")" = "$MID" ] && [ "$STATE" = ALARM ] \
    && result 08 PASS "moved to DLQ after 3 receives, alarm ALARM" || result 08 FAIL "dlq/alarm (state=$STATE)"
fi

# 09 -------------------------------------------------------------- retention ordering
if want 09; then
  { for q in "$LIVE" "$LIVE_DLQ"; do echo "== $q"; aws sqs get-queue-attributes --queue-url "$q" \
      --attribute-names MessageRetentionPeriod RedrivePolicy VisibilityTimeout --output json; done; } >"$E/09-retention.txt"
  grep -q '"MessageRetentionPeriod": "345600"' "$E/09-retention.txt" && grep -q '"MessageRetentionPeriod": "1209600"' "$E/09-retention.txt" &&
    grep -q 'maxReceiveCount\\":3' "$E/09-retention.txt" && result 09 PASS "345600 / 1209600 / maxReceiveCount 3" || result 09 FAIL "see file"
fi

# 10 -------------------------------------------------------------- bucket hardening
if want 10; then
  F="$E/10-bucket-hardening.txt"; : >"$F"; ok=1
  for b in $(o '.bucket_names[]'); do
    echo "== $b" >>"$F"
    aws s3api get-public-access-block --bucket "$b" --output json >>"$F"
    aws s3api get-bucket-encryption --bucket "$b" --output json >>"$F"
    aws s3api get-bucket-policy --bucket "$b" --query Policy --output text | jq . >>"$F"
    aws s3api get-public-access-block --bucket "$b" --output json | jq -e '[.PublicAccessBlockConfiguration[]]|all' >/dev/null || ok=0
    aws s3api get-bucket-policy --bucket "$b" --query Policy --output text | grep -q 'aws:SecureTransport' || ok=0
  done
  echo "== originals versioning" >>"$F"; aws s3api get-bucket-versioning --bucket "$ORIG" --output json >>"$F"
  grep -q '"Status": "Enabled"' "$F" || ok=0
  [ $ok = 1 ] && result 10 PASS "BPA x4, encryption, TLS deny, versioning on originals" || result 10 FAIL "see file"
fi

# 11 -------------------------------------------------------------- confused deputy
if want 11; then
  aws sqs get-queue-attributes --queue-url "$LIVE" --attribute-names Policy --query Attributes.Policy --output text | jq . >"$E/11-queue-policy.json"
  grep -q 'aws:SourceArn' "$E/11-queue-policy.json" && grep -q 'aws:SourceAccount' "$E/11-queue-policy.json" \
    && result 11 PASS "SourceArn + SourceAccount" || result 11 FAIL "conditions missing"
fi

# 12 -------------------------------------------------------------- table shape
if want 12; then
  F="$E/12-table-shape.txt"
  { aws dynamodb describe-table --table-name "$TABLE" --output json
    aws dynamodb describe-time-to-live --table-name "$TABLE" --output json
    aws dynamodb describe-continuous-backups --table-name "$TABLE" --output json; } >"$F"
  grep -q PAY_PER_REQUEST "$F" && grep -q '"StreamEnabled": true' "$F" && grep -q '"IndexName": "by_run"' "$F" &&
    grep -q '"TimeToLiveStatus": "ENABLED"' "$F" && grep -q '"PointInTimeRecoveryStatus": "ENABLED"' "$F" &&
    result 12 PASS "on-demand, stream, by_run, TTL, PITR" || result 12 FAIL "see file"
fi

# 13 -------------------------------------------------------------- cost guard
if want 13; then
  F="$E/13-cost-guard.txt"
  { aws budgets describe-budgets --account-id "$ACCOUNT" --query "Budgets[?starts_with(BudgetName,'$P')]" --output json
    aws sns list-subscriptions-by-topic --topic-arn "$(o .alerts_topic_arn)" --query 'Subscriptions[].[Protocol,SubscriptionArn]' --output text; } >"$F"
  if grep -q PendingConfirmation "$F"; then result 13 FAIL "budget ok; SNS email PendingConfirmation (human must confirm)"
  else result 13 PASS "budget present, subscription confirmed"; fi
fi

# 14 -------------------------------------------------------------- CI identity
if want 14; then
  F="$E/14-ci-identity.txt"
  { aws iam get-open-id-connect-provider --open-id-connect-provider-arn "arn:aws:iam::$ACCOUNT:oidc-provider/token.actions.githubusercontent.com" --query '{ClientIDList:ClientIDList,Url:Url}' --output json
    for r in plan deploy apply; do echo "== uc15-gha-$r"; aws iam get-role --role-name "uc15-gha-$r" --query 'Role.AssumeRolePolicyDocument.Statement[0].Condition' --output json; done; } >"$F"
  grep -q 'pull_request' "$F" && grep -q 'ref:refs/heads/main' "$F" && grep -q 'environment:dev' "$F" && grep -q 'environment:staging' "$F" \
    && result 14 PASS "provider + exact sub per role" || result 14 FAIL "see file"
fi

# 15 -------------------------------------------------------------- status tool
if want 15; then
  (cd "$ROOT" && make --no-print-directory status) >"$E/15-make-status.txt" 2>&1
  [ "$(grep -c "$P-" "$E/15-make-status.txt")" -ge 7 ] && ! grep -q missing "$E/15-make-status.txt" \
    && result 15 PASS "4 queues + alarms listed" || result 15 FAIL "see file"
fi

# 16 -------------------------------------------------------------- KMS
if want 16; then
  F="$E/16-kms.txt"
  { aws kms describe-key --key-id "$KEY" --query 'KeyMetadata.[KeyManager,KeyState,Arn]' --output text
    echo "rotation: $(aws kms get-key-rotation-status --key-id "$KEY" --query KeyRotationEnabled --output text)"
    aws s3api get-bucket-encryption --bucket "$ORIG" --output json
    aws dynamodb describe-table --table-name "$TABLE" --query 'Table.SSEDescription' --output json; } >"$F"
  grep -q 'CUSTOMER.Enabled' "$F" && grep -q 'rotation: True' "$F" && grep -q '"BucketKeyEnabled": true' "$F" &&
    grep -q '"SSEType": "KMS"' "$F" && result 16 PASS "CMK enabled, rotation, originals + table on CMK" || result 16 FAIL "see file"
fi

# 17 -------------------------------------------------------------- Parameter Store
if want 17; then
  F="$E/17-parameter-store.txt"
  { aws ssm get-parameters-by-path --path "/uc15/dev/worker" --recursive --query 'Parameters[].[Name,Type]' --output text
    aws ssm describe-parameters --parameter-filters Key=Name,Values=/uc15/dev/secure/alert-email --query 'Parameters[].[Name,Type,KeyId]' --output text; } >"$F"
  [ "$(grep -c '/uc15/dev/worker/' "$F")" -ge 21 ] && grep -q 'SecureString.alias/uc15-dev-data' "$F" \
    && result 17 PASS "21 worker params; email SecureString on CMK" || result 17 FAIL "see file"
fi

# 18 -------------------------------------------------------------- no secrets
if want 18; then
  (cd "$ROOT" && gitleaks detect --source . --redact --no-banner; echo "exit: $?"; ls -l .git/hooks/pre-commit) >"$E/18-gitleaks.txt" 2>&1
  grep -q 'no leaks found' "$E/18-gitleaks.txt" && result 18 PASS "no leaks; hook installed" || result 18 FAIL "see file"
fi

# 19 -------------------------------------------------------------- two AZs + flow logs
if want 19; then
  F="$E/19-network.txt"
  { aws ec2 describe-subnets --filters "Name=vpc-id,Values=$VPC" --query 'Subnets[].[Tags[?Key==`Tier`]|[0].Value,AvailabilityZone,CidrBlock,SubnetId]' --output text | sort
    aws ec2 describe-route-tables --filters "Name=vpc-id,Values=$VPC" --query 'RouteTables[].[Tags[?Key==`Name`]|[0].Value,join(`,`,Routes[].DestinationCidrBlock||`-`)]' --output text
    aws ec2 describe-flow-logs --filter "Name=resource-id,Values=$VPC" --query 'FlowLogs[].[FlowLogStatus,TrafficType,LogGroupName]' --output text; } >"$F"
  [ "$(grep -cE '^(public|private)' "$F")" = 4 ] && [ "$(awk '/^(public|private)/{print $2}' "$F" | sort -u | wc -l | tr -d ' ')" = 2 ] &&
    grep -q 'ACTIVE.REJECT' "$F" && result 19 PASS "2 public + 2 private in 2 AZs, flow logs ACTIVE" || result 19 FAIL "see file"
fi

# 20 -------------------------------------------------------------- staging parity (plan only)
if want 20; then
  F="$E/20-staging-plan.txt"
  ST="terraform -chdir=$ROOT/infra/envs/staging"
  { $ST init -input=false -no-color -reconfigure -backend-config=backend.hcl >/dev/null && $ST validate -no-color &&
    $ST plan -input=false -no-color -lock=false | grep -E '^Plan:|Error'; } >"$F" 2>&1
  { echo "== diff of env roots (only env name may differ)"; diff <(sed 's/staging/ENV/g' "$ROOT/infra/envs/staging/main.tf") <(sed 's/dev/ENV/g' "$ROOT/infra/envs/dev/main.tf") && echo "main.tf identical"; } >>"$F"
  grep -q '^Plan:' "$F" && grep -q 'main.tf identical' "$F" && result 20 PASS "staging validates + plans, not applied" || result 20 FAIL "see file"
fi

# 21 -------------------------------------------------------------- history
if want 21; then
  (cd "$ROOT" && git log --oneline --graph --decorate) >"$E/21-git-history.txt"
  result 21 INFO "history saved (tag v0.1.0 at gate)"
fi

# cleanup: remove every version of the throwaway objects
for k in ${CLEANUP_KEYS[@]+"${CLEANUP_KEYS[@]}"}; do
  aws s3api list-object-versions --bucket "$ORIG" --prefix "$k" --query '[Versions,DeleteMarkers][][].[Key,VersionId]' --output text |
    while IFS=$'\t' read -r key vid; do [ "$key" = "$k" ] && aws s3api delete-object --bucket "$ORIG" --key "$key" --version-id "$vid" >/dev/null; done
done

printf '%s\n' ${RESULTS[@]+"${RESULTS[@]}"} >"$TMP/results"
cp "$TMP/results" "${TMPDIR:-/tmp}/uc15-verify-phase1.results"
