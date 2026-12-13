"""WebSocket `$connect`: validate the requested topic, then store the connection (TTL 2 h)."""

from __future__ import annotations

from typing import Any

from aws_lambda_powertools.utilities.typing import LambdaContext

from realtime import clients
from realtime.config import connection_settings
from realtime.connections import ConnectionStore
from realtime.observability import logger, tracer
from realtime.topics import parse_topic


def _response(status: int, body: str = "") -> dict[str, Any]:
    return {"statusCode": status, "body": body}


@logger.inject_lambda_context
@tracer.capture_lambda_handler
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    connection_id = str((event.get("requestContext") or {}).get("connectionId") or "")
    params = event.get("queryStringParameters") or {}
    topic = parse_topic(params.get("topic"))
    if not connection_id or topic is None:
        # A non-2xx answer on $connect makes API Gateway refuse the upgrade.
        logger.info("connect_rejected", extra={"connection_id": connection_id, "topic": params.get("topic")})
        return _response(400, "topic must be 'firehose' or 'image:<uuid>'")

    settings = connection_settings()
    ConnectionStore(clients.dynamodb(), settings.connections_table, settings.connection_ttl_s).add(connection_id, topic)
    logger.info("connected", extra={"connection_id": connection_id, "topic": topic})
    return _response(200)
