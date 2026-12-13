"""Images-table stream -> WebSocket (architecture §14, ADR-016).

Per changed ledger item: one `image` message to that image's subscribers. Per invocation: one `batch` message to
`firehose` subscribers. Heartbeats (lease renewals) change nothing a viewer can see and are not published.

Failure semantics (ReportBatchItemFailures): a record that cannot be parsed is logged and skipped (retrying cannot
help). A failure reading the connections table is transient, so the stream is retried from that record on; the records
before it are already published. A failed send to one connection is never a batch failure: the ledger is the source
of truth and the next update supersedes the lost one.
"""

from __future__ import annotations

from typing import Any

from aws_lambda_powertools.utilities.typing import LambdaContext
from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import BotoCoreError, ClientError

from realtime.fanout import Fanout, SendResult
from realtime.messages import ImageState, batch_message, image_message
from realtime.observability import count_sent, logger, metrics, tracer
from realtime.topics import FIREHOSE, image_topic
from realtime.wiring import build_fanout

_DESERIALIZER = TypeDeserializer()
_WRITES = ("INSERT", "MODIFY")


def _state(image: dict[str, Any] | None) -> ImageState | None:
    if not image:
        return None
    item = {key: _DESERIALIZER.deserialize(value) for key, value in image.items()}
    return ImageState.from_item(item)


def process_records(records: list[dict[str, Any]], fanout: Fanout) -> tuple[list[dict[str, str]], SendResult]:
    """Publish a stream batch. Returns (batchItemFailures, send totals)."""
    totals = SendResult()
    status_changes: list[ImageState] = []
    failures: list[dict[str, str]] = []

    for record in records:
        if record.get("eventName") not in _WRITES:
            continue  # REMOVE: TTL expiry of an upload that never happened
        change = record.get("dynamodb") or {}
        try:
            new = _state(change.get("NewImage"))
            old = _state(change.get("OldImage"))
        except (ValueError, TypeError, ArithmeticError):
            logger.exception("bad_stream_record", extra={"sequence": change.get("SequenceNumber")})
            continue
        if new is None or not new.visible_change(old):
            continue
        try:
            totals.add(fanout.publish(image_topic(new.image_id), image_message(new)))
        except (ClientError, BotoCoreError):
            logger.exception("connection_lookup_failed", extra={"image_id": new.image_id})
            failures.append({"itemIdentifier": str(change["SequenceNumber"])})
            break
        if old is None or old.status != new.status:
            status_changes.append(new)

    summary = batch_message(status_changes)
    if summary is not None:
        try:
            totals.add(fanout.publish(FIREHOSE, summary))
        except (ClientError, BotoCoreError):
            # Not worth replaying the whole batch for: the next batch carries fresh counts.
            logger.exception("firehose_lookup_failed")
    return failures, totals


@metrics.log_metrics
@logger.inject_lambda_context
@tracer.capture_lambda_handler
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    records: list[dict[str, Any]] = event.get("Records", [])
    failures, totals = process_records(records, build_fanout())
    count_sent(totals.sent)
    logger.info(
        "broadcast",
        extra={
            "records": len(records),
            "sent": totals.sent,
            "gone": totals.gone,
            "failed": totals.failed,
            "retry_from": failures[0]["itemIdentifier"] if failures else None,
        },
    )
    return {"batchItemFailures": failures}
