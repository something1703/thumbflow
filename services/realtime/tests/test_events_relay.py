from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from realtime import events_relay
from realtime.config import fanout_settings
from tests.conftest import FakeContext, FakeManagementApi

CTX: Any = FakeContext()
Validate = Callable[[str, Any], None]
CLUSTER = "arn:aws:ecs:ap-south-1:123456789012:cluster/uc15-test"


def task_event(group: str = "service:uc15-test-worker-live", **detail: Any) -> dict[str, Any]:
    return {
        "source": "aws.ecs",
        "detail-type": "ECS Task State Change",
        "detail": {
            "clusterArn": CLUSTER,
            "taskArn": "arn:aws:ecs:ap-south-1:123456789012:task/uc15-test/7f3a9c0de1b24a6f8e5d4c3b2a190807",
            "group": group,
            "lastStatus": "RUNNING",
            "desiredStatus": "RUNNING",
            "capacityProviderName": "FARGATE_SPOT",
            **detail,
        },
    }


def test_task_event_becomes_task_message(
    api: FakeManagementApi, subscribe: Callable[[str, str], None], validate: Validate
) -> None:
    subscribe("tv", "firehose")
    subscribe("watcher", "image:0193a1f0-7c3e-7b2a-9d41-5e6f7a8b9c0d")
    assert events_relay.handler(task_event(), CTX) == {"relayed": True, "sent": 1}
    (msg,) = api.to("tv")
    validate("task", msg)
    assert msg["task"] == "7f3a9c0de1b24a6f8e5d4c3b2a190807"
    assert (msg["lane"], msg["last"], msg["desired"], msg["capacity"], msg["stopped_reason"]) == (
        "live",
        "RUNNING",
        "RUNNING",
        "FARGATE_SPOT",
        None,
    )
    assert api.to("watcher") == []


def test_stopped_backfill_task_carries_reason(
    api: FakeManagementApi, subscribe: Callable[[str, str], None], validate: Validate
) -> None:
    subscribe("tv", "firehose")
    event = task_event(
        "service:uc15-test-worker-backfill",
        lastStatus="STOPPED",
        desiredStatus="STOPPED",
        stoppedReason="Essential container in task exited",
    )
    events_relay.handler(event, CTX)
    msg = api.to("tv")[0]
    validate("task", msg)
    assert msg["lane"] == "backfill"
    assert msg["stopped_reason"] == "Essential container in task exited"


def test_service_action_and_alarm_events(
    api: FakeManagementApi, subscribe: Callable[[str, str], None], validate: Validate
) -> None:
    subscribe("tv", "firehose")
    events_relay.handler(
        {
            "detail-type": "ECS Service Action",
            "resources": ["arn:aws:ecs:ap-south-1:123456789012:service/uc15-test/uc15-test-worker-live"],
            "detail": {"eventType": "INFO", "eventName": "SERVICE_STEADY_STATE"},
        },
        CTX,
    )
    events_relay.handler(
        {
            "detail-type": "CloudWatch Alarm State Change",
            "detail": {
                "alarmName": "uc15-test-live-dlq-not-empty",
                "state": {"value": "ALARM", "reason": "Threshold Crossed"},
            },
        },
        CTX,
    )
    service, alarm = api.to("tv")
    validate("service", service)
    validate("alarm", alarm)
    assert (service["lane"], service["event"]) == ("live", "SERVICE_STEADY_STATE")
    assert (alarm["name"], alarm["state"]) == ("uc15-test-live-dlq-not-empty", "ALARM")


@pytest.mark.parametrize(
    "event",
    [
        task_event("service:someone-elses-service"),
        task_event("family:adhoc-loadgen"),
        {
            "detail-type": "ECS Service Action",
            "resources": ["arn:aws:ecs:ap-south-1:1:service/c/other"],
            "detail": {"eventName": "X"},
        },
        {"detail-type": "ECS Service Action", "detail": {}},
        {"detail-type": "Something Else", "detail": {}},
        {},
    ],
)
def test_irrelevant_events_are_ignored(
    event: dict[str, Any], api: FakeManagementApi, subscribe: Callable[[str, str], None]
) -> None:
    subscribe("tv", "firehose")
    assert events_relay.handler(event, CTX) == {"relayed": False}
    assert api.posts == []


def test_store_failure_is_raised_so_eventbridge_retries(
    monkeypatch: pytest.MonkeyPatch, api: FakeManagementApi, table: Any
) -> None:
    from botocore.exceptions import ClientError

    from realtime.connections import ConnectionStore

    def boom(self: ConnectionStore, topic: str) -> list[str]:
        raise ClientError({"Error": {"Code": "InternalServerError", "Message": "x"}}, "Query")

    monkeypatch.setattr(ConnectionStore, "subscribers", boom)
    with pytest.raises(ClientError):
        events_relay.handler(task_event(), CTX)


def test_unknown_service_names_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_SERVICE_NAME", "")
    monkeypatch.setenv("BACKFILL_SERVICE_NAME", "")
    fanout_settings.cache_clear()
    assert events_relay.build_message(task_event("service:"), fanout_settings()) is None
