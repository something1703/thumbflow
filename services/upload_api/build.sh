#!/usr/bin/env bash
# Build the upload API Lambda package: dist/upload-api.zip (linux/arm64, python3.12, handler upload_api.app.handler).
#
#   ./build.sh [--fault-mode none|api_5xx]
#
# Dependencies come from uv.lock and are installed as aarch64 manylinux wheels, so the zip is correct on any build
# host (x86 laptop, arm64 CI runner). The boto3 family is NOT packaged: the python3.12 runtime provides it.
# --fault-mode api_5xx stamps the canary-rollback rehearsal flag (Phase 4.9 / E7b) into the *staging copy* of
# upload_api/_build.py; the source tree is never modified. Never deploy an api_5xx build outside that rehearsal.
set -euo pipefail

fault_mode=none
while [ $# -gt 0 ]; do
  case "$1" in
    --fault-mode) fault_mode="${2:?--fault-mode needs a value}"; shift 2 ;;
    *) echo "usage: $0 [--fault-mode none|api_5xx]" >&2; exit 2 ;;
  esac
done
case "$fault_mode" in none | api_5xx) ;; *) echo "fault mode must be none or api_5xx, got '$fault_mode'" >&2; exit 2 ;; esac

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$here"
dist="$here/dist"
stage="$dist/package"
zip_path="$dist/upload-api.zip"

rm -rf "$stage" "$zip_path"
mkdir -p "$stage"

reqs="$(mktemp)"
trap 'rm -f "$reqs"' EXIT
# The runtime ships boto3 with a matching botocore, jmespath, dateutil, urllib3 and s3transfer: packaging our own
# (aws-xray-sdk pulls botocore in) would shadow them and risk a boto3/botocore mismatch.
uv export --frozen --no-dev --no-hashes --no-emit-project --format requirements-txt \
  --no-emit-package boto3 --no-emit-package botocore --no-emit-package s3transfer --no-emit-package jmespath \
  --no-emit-package python-dateutil --no-emit-package six --no-emit-package urllib3 \
  -o "$reqs" >/dev/null

uv pip install --quiet \
  --python-platform aarch64-manylinux2014 \
  --python-version 3.12 \
  --only-binary=:all: \
  --no-deps \
  --target "$stage" \
  -r "$reqs"

cp -R src/upload_api "$stage/upload_api"
printf '"""Build-time constants (stamped by build.sh)."""\n\nFAULT_MODE = "%s"\n' "$fault_mode" > "$stage/upload_api/_build.py"

rm -f "$stage/.lock"
find "$stage" -name '__pycache__' -type d -prune -exec rm -rf {} +
find "$stage" -name '*.pyc' -delete
find "$stage" -type d -name 'tests' -path '*site-packages*' -prune -exec rm -rf {} + 2>/dev/null || true

# Fixed timestamps and sorted entries so identical inputs give an identical zip (publish-version then reports
# "no change" for a redeploy of the same commit instead of creating a new version).
find "$stage" -exec touch -t 202001010000 {} +
(cd "$stage" && find . -type f | LC_ALL=C sort | zip -X -q "$zip_path" -@)

size="$(wc -c < "$zip_path" | tr -d ' ')"
echo "built $zip_path (${size} bytes, FAULT_MODE=${fault_mode})"
if [ "$size" -gt 45000000 ]; then
  echo "package is close to the 50 MB direct-upload limit" >&2
  exit 1
fi
