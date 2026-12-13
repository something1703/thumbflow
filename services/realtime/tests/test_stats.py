from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import boto3
import pytest
from botocore.exceptions import ClientError

from realtime import clients, stats
from tests.conftest import REGION, FakeContext

CTX: Any = FakeContext()
Validate = Callable[[str, Any], None]


@pytest.fixture
def queues(aws: None, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    sqs = boto3.client("sqs", region_name=REGION)
    urls = {
        name: sqs.create_queue(QueueName=f"uc15-test-{name}")["QueueUrl"]
        for name in ("live", "live-dlq", "backfill", "backfill-dlq")
    }
    for var, name in {
        "LIVE_QUEUE_URL": "live",
        "LIVE_DLQ_URL": "live-dlq",
        "BACKFILL_QUEUE_URL": "backfill",
        "BACKFILL_DLQ_URL": "backfill-dlq",
    }.items():
        monkeypatch.setenv(var, urls[name])
    monkeypatch.setenv("SCALING_MODE", "backlog_per_task")
    monkeypatch.setenv("MALWARE_GATE", "true")
    yield urls


def put(url: str, count: int) -> None:
    sqs = boto3.client("sqs", region_name=REGION)
    for i in range(count):
        sqs.send_message(QueueUrl=url, MessageBody=str(i))


def make_cluster() -> None:
    ecs = boto3.client("ecs", region_name=REGION)
    ecs.create_cluster(clusterName="uc15-test")
    ecs.register_task_definition(
        family="w",
        containerDefinitions=[{"name": "w", "image": "x", "memory": 64}],
        requiresCompatibilities=["FARGATE"],
        cpu="256",
        memory="512",
        networkMode="awsvpc",
    )
    ecs.create_service(cluster="uc15-test", serviceName="uc15-test-worker-live", taskDefinition="w", desiredCount=3)


def test_stats_follow_the_contract(queues: dict[str, str], validate: Validate) -> None:
    put(queues["live"], 4)
    put(queues["live-dlq"], 2)
    make_cluster()

    response = stats.handler({}, CTX)

    assert response["statusCode"] == 200
    assert response["headers"]["Cache-Control"] == "max-age=2"
    assert response["headers"]["Content-Type"] == "application/json"
    body = json.loads(response["body"])
    validate("stats", body)
    assert body["queues"]["live"] == {"visible": 4, "in_flight": 0, "delayed": 0}
    assert body["queues"]["live_dlq"] == {"visible": 2}
    assert body["queues"]["backfill"]["visible"] == 0
    assert body["services"]["live"]["desired"] == 3
    assert body["services"]["backfill"] == {"desired": 0, "running": 0, "pending": 0}  # service does not exist
    assert body["scaling_mode"] == "backlog_per_task"
    assert body["malware_gate"] is True


def test_in_flight_is_counted(queues: dict[str, str]) -> None:
    put(queues["live"], 3)
    boto3.client("sqs", region_name=REGION).receive_message(
        QueueUrl=queues["live"], MaxNumberOfMessages=2, VisibilityTimeout=60
    )
    make_cluster()
    body = json.loads(stats.handler({}, CTX)["body"])
    assert body["queues"]["live"]["visible"] == 1
    assert body["queues"]["live"]["in_flight"] == 2


def test_result_is_cached_for_a_second(queues: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    make_cluster()
    first = stats.handler({}, CTX)
    put(queues["live"], 5)
    assert stats.handler({}, CTX)["body"] == first["body"]  # served from the 1 s cache

    clock = {"now": 0.0}
    monkeypatch.setattr(stats.time, "monotonic", lambda: clock["now"])
    stats.reset_cache()
    clock["now"] = 100.0
    a = stats.handler({}, CTX)
    put(queues["live"], 1)
    clock["now"] = 100.5
    assert stats.handler({}, CTX)["body"] == a["body"]
    clock["now"] = 101.1
    assert json.loads(stats.handler({}, CTX)["body"])["queues"]["live"]["visible"] == 6


def test_upstream_failure_is_503_and_not_cached(queues: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    make_cluster()
    real = clients.sqs()

    class Broken:
        def get_queue_attributes(self, **_: Any) -> Any:
            raise ClientError({"Error": {"Code": "ServiceUnavailable", "Message": "x"}}, "GetQueueAttributes")

    monkeypatch.setattr(clients, "sqs", Broken)
    response = stats.handler({}, CTX)
    assert response["statusCode"] == 503
    assert response["headers"]["Cache-Control"] == "no-store"
    assert json.loads(response["body"])["error"]["code"] == "UPSTREAM_UNAVAILABLE"

    monkeypatch.setattr(clients, "sqs", lambda: real)
    assert stats.handler({}, CTX)["statusCode"] == 200


def test_no_service_names_means_zero_services(queues: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_SERVICE_NAME", "")
    monkeypatch.setenv("BACKFILL_SERVICE_NAME", "")
    body = json.loads(stats.handler({}, CTX)["body"])
    assert body["services"]["live"] == {"desired": 0, "running": 0, "pending": 0}
