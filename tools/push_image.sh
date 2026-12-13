#!/usr/bin/env bash
# Push the locally built worker image to ECR under an immutable sha-<git sha> tag.
# Usage: tools/push_image.sh <env> <tag>     (make push)
set -euo pipefail
ENV="${1:?env}"; TAG="${2:?tag}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if [ -n "$(git -C "$ROOT" status --porcelain -- services/worker)" ]; then
  echo "services/worker has uncommitted changes: commit first so ${TAG} describes the image" >&2
  exit 1
fi
REPO="$(terraform -chdir="$ROOT/infra/envs/$ENV" output -json stack | jq -r '.ecr_repository_urls.worker')"
REGISTRY="${REPO%%/*}"
REPO_NAME="${REPO#*/}"

if aws ecr describe-images --repository-name "$REPO_NAME" --image-ids imageTag="$TAG" >/dev/null 2>&1; then
  echo "already in ECR: ${REPO}:${TAG}"
else
  aws ecr get-login-password | docker login --username AWS --password-stdin "$REGISTRY" >/dev/null
  docker tag "thumbflow-worker:${TAG}" "${REPO}:${TAG}"
  docker push --quiet "${REPO}:${TAG}"
fi
aws ecr describe-images --repository-name "$REPO_NAME" --image-ids imageTag="$TAG" \
  --query 'imageDetails[0].{tag:imageTags[0],digest:imageDigest,bytes:imageSizeInBytes,pushed:imagePushedAt}' --output json
echo "worker_image_tag = \"${TAG}\""
