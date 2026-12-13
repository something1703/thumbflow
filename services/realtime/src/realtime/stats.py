"""`GET /v1/stats` (02-contracts §9): queue depths and service counts, cached 1 s per container.

CloudFront caches the response for 2 s (`Cache-Control: max-age=2`), so N viewers cost about one origin call per edge
per 2 s; the in-memory cache additionally collapses concurrent edges onto one set of AWS calls.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

from aws_lambda_powertools.utilities.typing import LambdaContext
from botocore.exceptions import BotoCoreError, ClientError

from realtime import clients
from realtime.config import StatsSettings, stats_settings
from realtime.messages import now_ms
from realtime.observability import logger, tracer

if TYPE_CHECKING:
    from mypy_boto3_sqs.literals import QueueAttributeNameType

CACHE_CONTROL = "max-age=2"
_QUEUE_ATTRS: list[QueueAttributeNameType] = [
    "ApproximateNumberOfMessages",
    "ApproximateNumberOfMessagesNotVisible",
    "ApproximateNumberOfMessagesDelayed",
]

# (monotonic deadline, JSON body) of the last successful computation.
_cache: tuple[float, str] | None = None


def reset_cache() -> None:
    global _cache  # noqa: PLW0603 - module-level cache is the point (one per warm container)
    _cache = None


def _queue_counts(queue_url: str) -> dict[str, int]:
    attrs = clients.sqs().get_queue_attributes(QueueUrl=queue_url, AttributeNames=_QUEUE_ATTRS)["Attributes"]
    return {
        "visible": int(attrs.get("ApproximateNumberOfMessages", 0)),
        "in_flight": int(attrs.get("ApproximateNumberOfMessagesNotVisible", 0)),
        "delayed": int(attrs.get("ApproximateNumberOfMessagesDelayed", 0)),
    }


def _services(settings: StatsSettings) -> dict[str, dict[str, int]]:
    lanes = {"live": settings.live_service_name, "backfill": settings.backfill_service_name}
    result = {lane: {"desired": 0, "running": 0, "pending": 0} for lane in lanes}
    names = [name for name in lanes.values() if name]
    if not names:
        return result
    response = clients.ecs().describe_services(cluster=settings.cluster_name, services=names)
    by_name = {svc.get("serviceName", ""): svc for svc in response.get("services", [])}
    for lane, name in lanes.items():
        svc = by_name.get(name)
        if svc is not None:
            result[lane] = {
                "desired": int(svc.get("desiredCount", 0)),
                "running": int(svc.get("runningCount", 0)),
                "pending": int(svc.get("pendingCount", 0)),
            }
    return result


def compute(settings: StatsSettings) -> dict[str, Any]:
    urls = {
        "live": settings.live_queue_url,
        "live_dlq": settings.live_dlq_url,
        "backfill": settings.backfill_queue_url,
        "backfill_dlq": settings.backfill_dlq_url,
    }
    with ThreadPoolExecutor(max_workers=len(urls) + 1) as pool:
        counts = {name: pool.submit(_queue_counts, url) for name, url in urls.items()}
        services = pool.submit(_services, settings)
        queues: dict[str, Any] = {
            name: (future.result() if not name.endswith("_dlq") else {"visible": future.result()["visible"]})
            for name, future in counts.items()
        }
        return {
            "ts": now_ms(),
            "queues": queues,
            "services": services.result(),
            "scaling_mode": settings.scaling_mode,
            "malware_gate": settings.malware_gate,
        }


def _response(status: int, body: str, cache_control: str) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json", "Cache-Control": cache_control},
        "body": body,
    }


@logger.inject_lambda_context
@tracer.capture_lambda_handler
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    global _cache  # noqa: PLW0603
    settings = stats_settings()
    now = time.monotonic()
    if _cache is not None and now < _cache[0]:
        return _response(200, _cache[1], CACHE_CONTROL)
    try:
        body = json.dumps(compute(settings), separators=(",", ":"))
    except (ClientError, BotoCoreError):
        logger.exception("stats_failed")
        error = {"error": {"code": "UPSTREAM_UNAVAILABLE", "message": "could not read queue or service state"}}
        return _response(503, json.dumps(error), "no-store")
    _cache = (now + settings.stats_cache_s, body)
    return _response(200, body, CACHE_CONTROL)
