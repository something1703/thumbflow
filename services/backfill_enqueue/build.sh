#!/usr/bin/env bash
# Build dist/backfill_enqueue.zip for the python3.12 / arm64 Lambda runtime.
# Dependencies are resolved from uv.lock and installed as aarch64 manylinux wheels, so the zip is identical whether it is
# built on an x86 laptop, an Apple-silicon laptop or a GitHub runner. boto3 comes from the runtime and is not packaged.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$here"

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
mkdir -p dist

uv export --frozen --no-dev --no-emit-project --no-hashes --quiet -o "$stage/requirements.txt"
uv pip install --quiet --requirement "$stage/requirements.txt" --target "$stage/pkg" \
  --python-platform aarch64-manylinux2014 --python-version 3.12 --only-binary=:all:
cp -R src/backfill_enqueue "$stage/pkg/backfill_enqueue"

# aws-xray-sdk pulls in botocore (22 MB), which the Lambda runtime already ships together with boto3.
rm -rf "$stage/pkg/botocore" "$stage"/pkg/botocore-*.dist-info

find "$stage/pkg" -name '__pycache__' -type d -prune -exec rm -rf {} +
find "$stage/pkg" -exec touch -t 202001010000 {} +   # reproducible zip: fixed mtimes

rm -f dist/backfill_enqueue.zip
(cd "$stage/pkg" && find . -type f -o -type l | LC_ALL=C sort | zip -X -q -@ "$here/dist/backfill_enqueue.zip")
echo "$here/dist/backfill_enqueue.zip"
