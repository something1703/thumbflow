"""Connections table (architecture §6): PK `connection_id`, attribute `topic`, TTL `expires_at`, GSI `by_topic`."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.client import DynamoDBClient

TOPIC_INDEX = "by_topic"


class ConnectionStore:
    def __init__(self, client: DynamoDBClient, table: str, ttl_s: int) -> None:
        self._ddb = client
        self._table = table
        self._ttl_s = ttl_s

    def add(self, connection_id: str, topic: str, now_s: int | None = None) -> None:
        now = int(time.time()) if now_s is None else now_s
        self._ddb.put_item(
            TableName=self._table,
            Item={
                "connection_id": {"S": connection_id},
                "topic": {"S": topic},
                "connected_at": {"N": str(now)},
                "expires_at": {"N": str(now + self._ttl_s)},
            },
        )

    def remove(self, connection_id: str) -> None:
        """Idempotent: deleting an unknown connection is not an error."""
        self._ddb.delete_item(TableName=self._table, Key={"connection_id": {"S": connection_id}})

    def subscribers(self, topic: str) -> list[str]:
        """Connection IDs subscribed to `topic` (paginates the GSI)."""
        ids: list[str] = []
        paginator = self._ddb.get_paginator("query")
        for page in paginator.paginate(
            TableName=self._table,
            IndexName=TOPIC_INDEX,
            KeyConditionExpression="topic = :t",
            ExpressionAttributeValues={":t": {"S": topic}},
            ProjectionExpression="connection_id",
        ):
            ids.extend(item["connection_id"]["S"] for item in page.get("Items", []))
        return ids
