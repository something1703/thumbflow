#!/usr/bin/env bash
# One experiment run end to end (docs/05-experiments.md §1): recorder first, then the load, then wait for the
# recorder (it stops after 5 idle minutes, i.e. once the lanes are back at zero), reconcile, charts.
#   tools/experiment.sh <run_id> <shape> "<loadgen args>" [local|remote] [report args...]
# Example: tools/experiment.sh e2-burst-01 burst "--count 5000 --corpus mixed-v1 --concurrency 64" remote --experiment E2
set -euo pipefail

run="$1" shape="$2" load_args="$3" where="${4:-remote}"
shift $(( $# >= 4 ? 4 : $# ))
env="${ENV:-dev}"
logs="runs/$run/logs"
mkdir -p "$logs"

log() { printf '[experiment %s] %s\n' "$(date +%T)" "$*"; }

log "$run: recorder"
make --no-print-directory record RUN="$run" ENV="$env" >"$logs/record.log" 2>&1 &
recorder=$!
sleep 10

log "$run: load ($shape, $where) $load_args"
if [ "$where" = local ]; then
  make --no-print-directory load RUN="$run" ENV="$env" SHAPE="$shape" ARGS="$load_args" >"$logs/load.log" 2>&1
else
  make --no-print-directory load-remote RUN="$run" ENV="$env" SHAPE="$shape" ARGS="$load_args" >"$logs/load.log" 2>&1
fi
log "$run: load finished; waiting for the recorder (lanes back at zero + 5 idle minutes)"
wait "$recorder"

log "$run: reconcile"
if make --no-print-directory reconcile RUN="$run" ENV="$env" >"$logs/reconcile.log" 2>&1; then
  verdict=pass
else
  verdict="FAIL (exit $?)"
fi
log "$run: reconcile $verdict"

log "$run: report"
make --no-print-directory report RUN="$run" ENV="$env" ARGS="$*" >"$logs/report.log" 2>&1 || log "report failed: see $logs/report.log"
log "$run: done (reconcile $verdict)"
