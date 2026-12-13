#!/usr/bin/env bash
# Build dist/realtime.zip: the `realtime` package plus its pure-Python and arm64 binary dependencies, for the
# python3.12 / arm64 Lambda runtime. boto3 is provided by the runtime and is not packaged.
set -euo pipefail
cd "$(dirname "$0")"

out=dist
stage="$out/package"
rm -rf "$out"
mkdir -p "$stage"

# The runtime ships boto3 with a matching botocore, jmespath, dateutil, urllib3 and s3transfer: packaging our own
# botocore (pulled in by aws-xray-sdk) would shadow it and risk a boto3/botocore version mismatch.
uv export --frozen --no-dev --no-hashes --no-emit-project --format requirements-txt \
  --no-emit-package boto3 --no-emit-package botocore --no-emit-package s3transfer --no-emit-package jmespath \
  --no-emit-package python-dateutil --no-emit-package six --no-emit-package urllib3 \
  -o "$out/requirements.txt" >/dev/null
uv pip install --quiet --no-deps --target "$stage" \
  --python-version 3.12 --python-platform aarch64-manylinux2014 --only-binary=:all: \
  -r "$out/requirements.txt"
cp -R src/realtime "$stage/realtime"

find "$stage" -name '__pycache__' -type d -prune -exec rm -rf {} +
rm -rf "$stage/bin"
find "$stage" -name '*.dist-info' -type d -prune -exec rm -rf {} +
# Fixed timestamps and sorted entries so identical inputs give an identical zip.
find "$stage" -exec touch -t 202001010000 {} +
(cd "$stage" && find . -type f | LC_ALL=C sort | zip -X -q -@ "../realtime.zip")

rm -rf "$stage" "$out/requirements.txt"
echo "built $out/realtime.zip ($(du -h "$out/realtime.zip" | cut -f1))"
