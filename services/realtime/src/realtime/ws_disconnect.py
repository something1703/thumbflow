"""WebSocket `$disconnect`: forget the connection (idempotent; the table TTL is the backstop)."""

from __future__ import annotations

from typing import Any

from aws_lambda_powertools.utilities.typing import LambdaContext

from realtime import clients
from realtime.config import connection_settings
from realtime.connections import ConnectionStore
from realtime.observability import logger, tracer


@logger.inject_lambda_context
@tracer.capture_lambda_handler
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    connection_id = str((event.get("requestContext") or {}).get("connectionId") or "")
    if connection_id:
        settings = connection_settings()
        ConnectionStore(clients.dynamodb(), settings.connections_table, settings.connection_ttl_s).remove(connection_id)
        logger.info("disconnected", extra={"connection_id": connection_id})
    return {"statusCode": 200}
