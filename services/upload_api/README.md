# services/upload_api

Lambda (Python 3.12, arm64, Powertools) behind an API Gateway HTTP API: it issues presigned POST uploads and serves
image status. Phase 4.1; architecture §11, contracts §9, ADR-026 (canary deployment).

| Route | What |
|---|---|
| `POST /v1/uploads` | Validates `content_type` (jpeg/png/webp allowlist), `0 < size_bytes <= MAX_BYTES` (15 MiB), `run_id` (`^[a-z0-9-]{3,40}$`). Generates a UUIDv7, writes ledger item `AWAITING_UPLOAD` (`expires_at` = now + 24 h, `attribute_not_exists(image_id)`), returns `201` with a presigned POST (300 s). |
| `GET /v1/images/{id}` | The ledger item without lease fields, plus `urls` (`<CDN_BASE>/t/{id}/v{spec}/{variant}.{fmt}`). `404` if unknown, `400` for a malformed id. |

The presigned POST carries exactly these conditions: bucket, the exact key `uploads/{id}/original.{ext}`, the exact
`Content-Type`, the exact `x-amz-meta-run-id`, `content-length-range 1..MAX_BYTES`, expiry 300 s. No `starts-with`.
The `fields` embed the role's session token: they are never logged. Errors are `{"error":{"code","message"}}`:
`400` validation, `503` ledger unavailable, `404` unknown route. Every response is `Cache-Control: no-store`.

## Configuration

`PARAM_PREFIX` (e.g. `/uc15/dev/api`) points at Parameter Store; the Powertools parameters utility reads the whole
path with a 60 s cache (`ORIGINALS_BUCKET`, `TABLE_NAME`, `MAX_BYTES`, `ALLOWED_TYPES`, `CDN_BASE`, `POST_EXPIRY_S`,
written by `infra/modules/upload_api`). A plain environment variable of the same name overrides the parameter (local
runs and tests). `CDN_BASE=/` means same origin (CloudFront serves `/t/*` next to `/api/*`).

## Fault injection (canary rollback rehearsal, Phase 4.9 / E7b)

`FAULT_MODE` is a **build flag**, not runtime configuration: `./build.sh --fault-mode api_5xx` stamps it into the
staging copy of `upload_api/_build.py` (the committed file always says `none`), and the handler then answers every
request with a handled `500`. API Gateway counts those as 5xx, `api-5xx-rate` trips while the canary takes 10 % of the
traffic, and CodeDeploy rolls the alias back. Run it with `deploy-lambdas` -> `fault_mode = api_5xx`. Never deploy such
a build outside the rehearsal. (The `FAULT_MODE` environment variable is honoured as well, for tests only.)

## Develop

```
uv sync
uv run ruff check src tests && uv run ruff format --check src tests
uv run mypy --strict src
uv run pytest --cov --cov-fail-under=85     # moto for DynamoDB/SSM, policy decoded from the real presigned POST
```

## Build and deploy

```
./build.sh                       # dist/upload-api.zip (arm64 wheels, boto3 left to the runtime; git-ignored)
./deploy.sh --function F --alias live --app A --group G --zip dist/upload-api.zip [--expect-rollback]
```

Terraform creates the function from the first zip and then ignores code changes (ADR-007 pattern);
`.github/workflows/deploy-lambdas.yml` runs `deploy.sh`: update code -> publish version -> CodeDeploy deployment with
an AppSpec (`CurrentVersion` -> `TargetVersion` for alias `live`) -> wait -> verify the alias -> job summary.
