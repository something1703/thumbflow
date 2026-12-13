from __future__ import annotations

from typing import Any

from realtime import clients, ws_connect, ws_disconnect
from realtime.connections import ConnectionStore
from tests.conftest import IMG, TABLE, FakeContext

CTX: Any = FakeContext()


def connect_event(connection_id: str, topic: str | None) -> dict[str, Any]:
    return {
        "requestContext": {"connectionId": connection_id, "routeKey": "$connect"},
        "queryStringParameters": None if topic is None else {"topic": topic},
    }


def stored(table: Any, connection_id: str) -> dict[str, Any] | None:
    return table.get_item(TableName=TABLE, Key={"connection_id": {"S": connection_id}}).get("Item")


def test_connect_stores_firehose_subscription_with_two_hour_ttl(table: Any) -> None:
    assert ws_connect.handler(connect_event("c1", "firehose"), CTX)["statusCode"] == 200
    item = stored(table, "c1")
    assert item is not None
    assert item["topic"]["S"] == "firehose"
    assert int(item["expires_at"]["N"]) - int(item["connected_at"]["N"]) == 7200


def test_connect_stores_image_topic_canonicalised(table: Any) -> None:
    assert ws_connect.handler(connect_event("c2", f"image:{IMG.upper()}"), CTX)["statusCode"] == 200
    item = stored(table, "c2")
    assert item is not None
    assert item["topic"]["S"] == f"image:{IMG}"


def test_connect_rejects_bad_or_missing_topic_and_stores_nothing(table: Any) -> None:
    for topic in (None, "", "everything", "image:not-a-uuid", f"image:{IMG}/x"):
        assert ws_connect.handler(connect_event("c3", topic), CTX)["statusCode"] == 400
    assert (
        ws_connect.handler({"queryStringParameters": {"topic": "firehose"}}, CTX)["statusCode"] == 400
    )  # no connection id
    assert stored(table, "c3") is None


def test_disconnect_removes_and_is_idempotent(table: Any) -> None:
    ws_connect.handler(connect_event("c4", "firehose"), CTX)
    event = {"requestContext": {"connectionId": "c4"}}
    assert ws_disconnect.handler(event, CTX)["statusCode"] == 200
    assert stored(table, "c4") is None
    assert ws_disconnect.handler(event, CTX)["statusCode"] == 200
    assert ws_disconnect.handler({}, CTX)["statusCode"] == 200


def test_subscribers_are_found_by_topic_and_paginated(table: Any) -> None:
    store = ConnectionStore(clients.dynamodb(), TABLE, 7200)
    for i in range(30):
        store.add(f"f{i}", "firehose")
    store.add("img", f"image:{IMG}")
    assert len(store.subscribers("firehose")) == 30
    assert store.subscribers(f"image:{IMG}") == ["img"]
    assert store.subscribers("image:00000000-0000-0000-0000-000000000000") == []
