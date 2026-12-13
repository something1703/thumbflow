from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws
from referencing import Registry, Resource

from realtime import clients, config, stats

REGION = "ap-south-1"
TABLE = "uc15-test-connections"
SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schemas"
IMG = "0193a1f0-7c3e-7b2a-9d41-5e6f7a8b9c0d"
IMG2 = "0193a1f0-7c3e-7b2a-9d41-5e6f7a8b9c0e"


class FakeContext:
    function_name = "test"
    memory_limit_in_mb = 256
    invoked_function_arn = "arn:aws:lambda:ap-south-1:123456789012:function:test"
    aws_request_id = "req-1"


class FakeManagementApi:
    """Stands in for the apigatewaymanagementapi client (botocore cannot reach a real endpoint here)."""

    def __init__(self) -> None:
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self.gone: set[str] = set()
        self.broken: set[str] = set()

    def post_to_connection(self, ConnectionId: str, Data: bytes) -> dict[str, Any]:
        if ConnectionId in self.gone:
            raise ClientError(
                {"Error": {"Code": "GoneException", "Message": "gone"}, "ResponseMetadata": {"HTTPStatusCode": 410}},
                "PostToConnection",
            )
        if ConnectionId in self.broken:
            raise ClientError(
                {
                    "Error": {"Code": "LimitExceededException", "Message": "slow down"},
                    "ResponseMetadata": {"HTTPStatusCode": 429},
                },
                "PostToConnection",
            )
        self.posts.append((ConnectionId, json.loads(Data)))
        return {}

    def to(self, connection_id: str) -> list[dict[str, Any]]:
        return [m for cid, m in self.posts if cid == connection_id]


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for key, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": REGION,
        "POWERTOOLS_TRACE_DISABLED": "1",
        "POWERTOOLS_METRICS_NAMESPACE": "UC15/Pipeline",
        "POWERTOOLS_SERVICE_NAME": "realtime",
        "CONNECTIONS_TABLE": TABLE,
        "WS_ENDPOINT": "https://abc123.execute-api.ap-south-1.amazonaws.com/dev",
        "LIVE_SERVICE_NAME": "uc15-test-worker-live",
        "BACKFILL_SERVICE_NAME": "uc15-test-worker-backfill",
        "CLUSTER_NAME": "uc15-test",
    }.items():
        monkeypatch.setenv(key, value)
    for fn in (
        config.connection_settings,
        config.fanout_settings,
        config.stats_settings,
        clients.dynamodb,
        clients.sqs,
        clients.ecs,
    ):
        fn.cache_clear()
    clients.management_api.cache_clear()
    stats.reset_cache()
    yield


@pytest.fixture
def aws() -> Iterator[None]:
    with mock_aws():
        yield


@pytest.fixture
def table(aws: None) -> Any:
    ddb = boto3.client("dynamodb", region_name=REGION)
    ddb.create_table(
        TableName=TABLE,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[
            {"AttributeName": "connection_id", "AttributeType": "S"},
            {"AttributeName": "topic", "AttributeType": "S"},
        ],
        KeySchema=[{"AttributeName": "connection_id", "KeyType": "HASH"}],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "by_topic",
                "KeySchema": [{"AttributeName": "topic", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "KEYS_ONLY"},
            }
        ],
    )
    return ddb


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeManagementApi:
    fake = FakeManagementApi()
    monkeypatch.setattr(clients, "management_api", lambda endpoint: fake)
    return fake


@pytest.fixture
def subscribe(table: Any) -> Callable[[str, str], None]:
    def _subscribe(connection_id: str, topic: str) -> None:
        table.put_item(TableName=TABLE, Item={"connection_id": {"S": connection_id}, "topic": {"S": topic}})

    return _subscribe


@pytest.fixture(scope="session")
def schema_registry() -> Registry[Any]:
    registry: Registry[Any] = Registry()
    for path in SCHEMA_DIR.glob("*.schema.json"):
        schema = json.loads(path.read_text())
        registry = registry.with_resource(schema["$id"], Resource.from_contents(schema))
    return registry


@pytest.fixture(scope="session")
def validate(schema_registry: Registry[Any]) -> Callable[[str, Any], None]:
    from jsonschema import Draft202012Validator

    def _validate(name: str, instance: Any) -> None:
        schema = json.loads((SCHEMA_DIR / f"{name}.schema.json").read_text())
        Draft202012Validator(schema, registry=schema_registry).validate(instance)

    return _validate
