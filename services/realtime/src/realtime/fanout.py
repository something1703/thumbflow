"""Post messages to WebSocket connections; delete connections that API Gateway reports as gone."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from botocore.exceptions import ClientError

from realtime.observability import logger

if TYPE_CHECKING:
    from mypy_boto3_apigatewaymanagementapi.client import ApiGatewayManagementApiClient

    from realtime.connections import ConnectionStore


@dataclass(slots=True)
class SendResult:
    sent: int = 0
    gone: int = 0
    failed: int = 0

    def add(self, other: SendResult) -> None:
        self.sent += other.sent
        self.gone += other.gone
        self.failed += other.failed


def _is_gone(err: ClientError) -> bool:
    code = err.response.get("Error", {}).get("Code", "")
    status = err.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return code in ("GoneException", "410") or status == 410


class Fanout:
    def __init__(self, api: ApiGatewayManagementApiClient, store: ConnectionStore, threads: int = 16) -> None:
        self._api = api
        self._store = store
        self._threads = threads

    def publish(self, topic: str, message: dict[str, Any]) -> SendResult:
        """Send `message` to every subscriber of `topic`. Store errors propagate; per-connection errors do not."""
        return self.send(self._store.subscribers(topic), message, topic)

    def send(self, connection_ids: list[str], message: dict[str, Any], topic: str = "") -> SendResult:
        result = SendResult()
        if not connection_ids:
            return result
        data = json.dumps(message, separators=(",", ":")).encode()
        workers = min(self._threads, len(connection_ids))
        if workers == 1:
            outcomes = [self._post(cid, data, topic) for cid in connection_ids]
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                outcomes = list(pool.map(lambda cid: self._post(cid, data, topic), connection_ids))
        for outcome in outcomes:
            result.add(outcome)
        return result

    def _post(self, connection_id: str, data: bytes, topic: str) -> SendResult:
        try:
            self._api.post_to_connection(ConnectionId=connection_id, Data=data)
        except ClientError as err:
            if _is_gone(err):
                self._drop(connection_id)
                return SendResult(gone=1)
            # Best effort: a throttled or failed send is logged, not retried (the next update supersedes it).
            logger.warning(
                "ws_send_failed",
                extra={"connection_id": connection_id, "topic": topic, "error": err.response.get("Error", {})},
            )
            return SendResult(failed=1)
        return SendResult(sent=1)

    def _drop(self, connection_id: str) -> None:
        try:
            self._store.remove(connection_id)
        except ClientError as err:
            logger.warning("stale_connection_delete_failed", extra={"connection_id": connection_id, "error": str(err)})
        else:
            logger.info("stale_connection_deleted", extra={"connection_id": connection_id})
