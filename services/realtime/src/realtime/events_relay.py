"""EventBridge -> `firehose`: ECS task/service events and the project's CloudWatch alarm transitions (§14)."""

from __future__ import annotations

from typing import Any

from aws_lambda_powertools.utilities.typing import LambdaContext
from botocore.exceptions import BotoCoreError, ClientError

from realtime.config import FanoutSettings, fanout_settings
from realtime.messages import Message, alarm_message, service_message, task_message
from realtime.observability import count_sent, logger, metrics, tracer
from realtime.topics import FIREHOSE
from realtime.wiring import build_fanout

TASK_EVENT = "ECS Task State Change"
SERVICE_EVENT = "ECS Service Action"
ALARM_EVENT = "CloudWatch Alarm State Change"


def _lane_of_service(name: str, settings: FanoutSettings) -> str | None:
    if name and name == settings.live_service_name:
        return "live"
    if name and name == settings.backfill_service_name:
        return "backfill"
    return None


def _last(arn: str) -> str:
    return arn.rsplit("/", 1)[-1]


def build_message(event: dict[str, Any], settings: FanoutSettings) -> Message | None:
    """Translate one EventBridge event; None for anything that is not ours or not a worker lane."""
    kind = event.get("detail-type")
    detail = event.get("detail") or {}

    if kind == TASK_EVENT:
        group = str(detail.get("group", ""))  # "service:<service name>"
        lane = _lane_of_service(group.removeprefix("service:"), settings)
        if lane is None:
            return None
        return task_message(
            task=_last(str(detail.get("taskArn", ""))),
            lane=lane,
            last=str(detail.get("lastStatus", "")),
            desired=str(detail.get("desiredStatus", "")),
            capacity=detail.get("capacityProviderName") or None,
            stopped_reason=detail.get("stoppedReason") or None,
        )

    if kind == SERVICE_EVENT:
        resources = event.get("resources") or []
        lane = _lane_of_service(_last(str(resources[0])) if resources else "", settings)
        if lane is None:
            return None
        return service_message(lane, str(detail.get("eventName", "")))

    if kind == ALARM_EVENT:
        state = detail.get("state") or {}
        return alarm_message(
            name=str(detail.get("alarmName", "")),
            state=str(state.get("value", "")),
            reason=str(state.get("reason", "")),
        )

    return None


@metrics.log_metrics
@logger.inject_lambda_context
@tracer.capture_lambda_handler
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    settings = fanout_settings()
    message = build_message(event, settings)
    if message is None:
        logger.info("event_ignored", extra={"detail_type": event.get("detail-type")})
        count_sent(0)
        return {"relayed": False}
    try:
        totals = build_fanout().publish(FIREHOSE, message)
    except (ClientError, BotoCoreError):
        logger.exception("relay_failed", extra={"type": message["type"]})
        raise  # EventBridge retries the invocation (bounded by the target retry policy)
    count_sent(totals.sent)
    logger.info("relayed", extra={"type": message["type"], "sent": totals.sent, "gone": totals.gone})
    return {"relayed": True, "sent": totals.sent}
