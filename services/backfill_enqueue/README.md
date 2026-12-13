# services/backfill_enqueue

Lambda invoked by S3 Batch Operations (invocation schema 2.0, `LambdaInvoke`) to enqueue backfill work (Phase 4.4,
architecture §13, ADR-020).

Per task (`bucket ARN`, URL-encoded `key`, `versionId`) it sends one shape-D message to the backfill queue
(`02-contracts.md` §4) and answers with a result code per `taskId`:

| Result | When |
|---|---|
| `Succeeded` | message sent |
| `TemporaryFailure` | SQS throttling, 5xx or network errors: Batch Operations retries the task |
| `PermanentFailure` | bad bucket ARN, key outside `uploads/`, bad `spec_version`, unsupported schema version, or SQS rejects the call |

The thumbnail spec comes from the job's `spec_version` user argument (set by `tools/backfill_manifest.py`) and falls back to
`DEFAULT_SPEC_VERSION`. Settings: `QUEUE_URL`, `DEFAULT_SPEC_VERSION` (environment, written by Terraform). Metric:
`BackfillEnqueued` (namespace `UC15/Pipeline`). A resend after a lost response is harmless: the worker ledger deduplicates.

```
uv run pytest --cov --cov-fail-under=85   # moto, includes the failure paths
uv run mypy --strict src && uv run ruff check . && uv run ruff format --check .
./build.sh                                # dist/backfill_enqueue.zip (arm64 wheels, botocore left to the runtime)
```
