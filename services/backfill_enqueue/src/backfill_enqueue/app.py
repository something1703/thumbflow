"""Lambda entry point `backfill_enqueue.app.handler` (architecture §13).

S3 Batch Operations invokes the function once per object (invocation schema 2.0). Each task becomes one shape-D
message on the backfill queue; the response reports a result code per task:
  Succeeded         message sent
  TemporaryFailure  throttling, 5xx or network trouble: Batch Operations retries the task
  PermanentFailure  the task can never succeed (bad key, bad bucket ARN, bad spec_version, queue rejects it)
A resend after a lost response is harmless: the worker ledger deduplicates (ADR-003).
"""

from __future__ import annotations

from functools import cache
from typing import TYPE_CHECKING, Any

import boto3
from aws_lambda_powertools import Logger, Metrics, Tracer
from aws_lambda_powertools.metrics import MetricUnit
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from backfill_enqueue.config import Settings, load_settings
from backfill_enqueue.tasks import (
    PERMANENT_FAILURE,
    SUCCEEDED,
    TEMPORARY_FAILURE,
    BadTask,
    Task,
    build_message,
    parse_invocation,
    parse_spec_version,
    parse_task,
    task_id_of,
)

if TYPE_CHECKING:
    from aws_lambda_powertools.utilities.typing import LambdaContext
    from mypy_boto3_sqs import SQSClient

TRANSIENT_CODES = frozenset(
    {
        "Throttling",
        "ThrottlingException",
        "ThrottledException",
        "RequestThrottled",
        "RequestLimitExceeded",
        "TooManyRequestsException",
        "ServiceUnavailable",
        "InternalError",
        "InternalFailure",
        "RequestTimeout",
        "RequestTimeoutException",
        "AWS.SimpleQueueService.KmsThrottled",
    }
)
TREAT_MISSING_KEYS_AS = PERMANENT_FAILURE

logger = Logger(service="backfill-enqueue")
tracer = Tracer(service="backfill-enqueue")
metrics = Metrics(namespace="UC15/Pipeline", service="backfill-enqueue")


@cache
def _sqs() -> SQSClient:
    return boto3.client(
        "sqs",
        config=Config(retries={"mode": "standard", "max_attempts": 3}, connect_timeout=3, read_timeout=8),
    )


def is_transient(exc: ClientError | BotoCoreError) -> bool:
    """Throttling, 5xx and connection trouble are worth a retry; everything else is a verdict."""
    if isinstance(exc, BotoCoreError):
        return True
    error = exc.response.get("Error", {})
    status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
    return error.get("Code") in TRANSIENT_CODES or status == 429 or status >= 500


def _result(task_id: str, code: str, message: str) -> dict[str, str]:
    return {"taskId": task_id, "resultCode": code, "resultString": message[:1024]}


def _enqueue(settings: Settings, task: Task, spec_version: int, job_id: str) -> dict[str, str]:
    body = build_message(task, spec_version=spec_version, job_id=job_id)
    context = {"task_id": task.task_id, "job_id": job_id, "key": task.key, "lane": "backfill"}
    try:
        sent = _sqs().send_message(QueueUrl=settings.queue_url, MessageBody=body)
    except (ClientError, BotoCoreError) as exc:
        code = exc.response.get("Error", {}).get("Code", "") if isinstance(exc, ClientError) else type(exc).__name__
        if is_transient(exc):
            logger.warning("enqueue_retry", extra={**context, "error": code})
            return _result(task.task_id, TEMPORARY_FAILURE, f"send_message {code}: retry")
        logger.error("enqueue_rejected", extra={**context, "error": code})
        return _result(task.task_id, PERMANENT_FAILURE, f"send_message {code}")
    logger.info("enqueued", extra={**context, "message_id": sent["MessageId"], "spec_version": spec_version})
    return _result(task.task_id, SUCCEEDED, sent["MessageId"])


@logger.inject_lambda_context
@tracer.capture_lambda_handler
@metrics.log_metrics
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    invocation = parse_invocation(event)
    settings = load_settings()
    results: list[dict[str, str]] = []
    try:
        spec_version: int | None = parse_spec_version(invocation.user_arguments, settings.default_spec_version)
        spec_error = ""
    except BadTask as exc:
        spec_version, spec_error = None, str(exc)

    for raw in invocation.tasks:
        task_id = task_id_of(raw)
        try:
            if invocation.schema_version != "2.0":
                raise BadTask(f"unsupported invocationSchemaVersion {invocation.schema_version!r}")
            if spec_version is None:
                raise BadTask(spec_error)
            task = parse_task(raw)
        except BadTask as exc:
            logger.warning("task_rejected", extra={"task_id": task_id, "job_id": invocation.job_id, "reason": str(exc)})
            results.append(_result(task_id, PERMANENT_FAILURE, str(exc)))
            continue
        results.append(_enqueue(settings, task, spec_version, invocation.job_id))

    # One datapoint per invocation (0 when every task failed) keeps the EMF record non-empty.
    metrics.add_metric(
        name="BackfillEnqueued", unit=MetricUnit.Count, value=sum(r["resultCode"] == SUCCEEDED for r in results)
    )
    return {
        "invocationSchemaVersion": invocation.schema_version,
        "treatMissingKeysAs": TREAT_MISSING_KEYS_AS,
        "invocationId": invocation.invocation_id,
        "results": results,
    }
