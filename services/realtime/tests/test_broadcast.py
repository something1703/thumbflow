from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from botocore.exceptions import ClientError

from realtime import broadcast, clients
from realtime.connections import ConnectionStore
from realtime.fanout import Fanout
from tests.conftest import IMG, IMG2, TABLE, FakeContext, FakeManagementApi

CTX: Any = FakeContext()
Validate = Callable[[str, Any], None]
Subscribe = Callable[[str, str], None]


def ddb_image(image_id: str, status: str, **extra: int | str) -> dict[str, Any]:
    image: dict[str, Any] = {"image_id": {"S": image_id}, "status": {"S": status}, "t_uploaded": {"N": "1500"}}
    for key, value in extra.items():
        image[key] = {"N": str(value)} if isinstance(value, int) else {"S": value}
    return image


def record(seq: int, name: str, new: dict[str, Any] | None, old: dict[str, Any] | None = None) -> dict[str, Any]:
    stream: dict[str, Any] = {"SequenceNumber": str(seq)}
    if new is not None:
        stream["NewImage"] = new
    if old is not None:
        stream["OldImage"] = old
    return {"eventName": name, "dynamodb": stream}


def run(records: list[dict[str, Any]]) -> dict[str, Any]:
    return broadcast.handler({"Records": records}, CTX)


def test_image_updates_go_to_that_images_subscribers_only(
    api: FakeManagementApi, subscribe: Subscribe, validate: Validate
) -> None:
    subscribe("watcher", f"image:{IMG}")
    subscribe("other", f"image:{IMG2}")
    subscribe("tv", "firehose")

    result = run([record(1, "MODIFY", ddb_image(IMG, "PROCESSING", t_picked=2000), ddb_image(IMG, "AWAITING_UPLOAD"))])

    assert result == {"batchItemFailures": []}
    assert [m["type"] for m in api.to("watcher")] == ["image"]
    validate("image", api.to("watcher")[0])
    assert api.to("other") == []
    assert [m["type"] for m in api.to("tv")] == ["batch"]  # firehose never receives per-image messages


def test_one_batch_message_per_invocation_summarises_status_changes(
    api: FakeManagementApi, subscribe: Subscribe, validate: Validate
) -> None:
    subscribe("tv", "firehose")
    records = [
        record(1, "MODIFY", ddb_image(IMG, "DONE", end_to_end_ms=2910), ddb_image(IMG, "PROCESSING")),
        record(2, "MODIFY", ddb_image(IMG2, "REJECTED", reason_code="CORRUPT"), ddb_image(IMG2, "PROCESSING")),
        record(3, "INSERT", ddb_image("0193a1f0-7c3e-7b2a-9d41-5e6f7a8b9c0f", "AWAITING_UPLOAD")),
    ]
    run(records)
    batches = api.to("tv")
    assert len(batches) == 1
    validate("batch", batches[0])
    assert batches[0]["counts"] == {"awaiting_upload": 1, "done": 1, "rejected": 1}
    assert batches[0]["samples"][0]["e2e_ms"] == 2910


def test_heartbeats_and_removals_are_not_published(api: FakeManagementApi, subscribe: Subscribe) -> None:
    subscribe("tv", "firehose")
    subscribe("watcher", f"image:{IMG}")
    same = ddb_image(IMG, "PROCESSING", t_picked=2000)
    beat = {**same, "lease_expires_at": {"N": "99999"}, "version": {"N": "7"}}
    run([record(1, "MODIFY", beat, same), record(2, "REMOVE", None, same)])
    assert api.posts == []


def test_progress_within_same_status_reaches_the_image_but_not_the_firehose(
    api: FakeManagementApi, subscribe: Subscribe
) -> None:
    subscribe("tv", "firehose")
    subscribe("watcher", f"image:{IMG}")
    old = ddb_image(IMG, "PROCESSING", t_picked=2000)
    new = ddb_image(IMG, "PROCESSING", t_picked=2000, t_written=2400)
    run([record(1, "MODIFY", new, old)])
    assert [m["type"] for m in api.to("watcher")] == ["image"]
    assert api.to("tv") == []


def test_gone_connections_are_deleted_and_do_not_fail_the_batch(
    api: FakeManagementApi, table: Any, subscribe: Subscribe
) -> None:
    subscribe("alive", "firehose")
    subscribe("dead", "firehose")
    subscribe("dead-img", f"image:{IMG}")
    api.gone = {"dead", "dead-img"}

    result = run([record(1, "MODIFY", ddb_image(IMG, "DONE"), ddb_image(IMG, "PROCESSING"))])

    assert result == {"batchItemFailures": []}
    assert len(api.to("alive")) == 1
    remaining = ConnectionStore(clients.dynamodb(), TABLE, 60)
    assert remaining.subscribers("firehose") == ["alive"]
    assert remaining.subscribers(f"image:{IMG}") == []


def test_throttled_send_is_best_effort_and_keeps_the_connection(api: FakeManagementApi, subscribe: Subscribe) -> None:
    subscribe("slow", "firehose")
    subscribe("fast", "firehose")
    api.broken = {"slow"}
    assert run([record(1, "MODIFY", ddb_image(IMG, "DONE"), ddb_image(IMG, "PROCESSING"))]) == {"batchItemFailures": []}
    assert len(api.to("fast")) == 1
    assert set(ConnectionStore(clients.dynamodb(), TABLE, 60).subscribers("firehose")) == {"fast", "slow"}


def test_unparseable_records_are_skipped_not_retried(api: FakeManagementApi, subscribe: Subscribe) -> None:
    subscribe("tv", "firehose")
    garbage = {"eventName": "MODIFY", "dynamodb": {"SequenceNumber": "1", "NewImage": {"image_id": {"BOGUS": "x"}}}}
    no_status = record(2, "INSERT", {"image_id": {"S": IMG}})
    unknown_status = record(3, "INSERT", ddb_image(IMG, "WEIRD"))
    good = record(4, "MODIFY", ddb_image(IMG, "DONE"), ddb_image(IMG, "PROCESSING"))
    assert run([garbage, no_status, unknown_status, good]) == {"batchItemFailures": []}
    assert api.to("tv")[0]["counts"] == {"done": 1}


def test_connections_table_failure_reports_first_failing_record(
    monkeypatch: pytest.MonkeyPatch, api: FakeManagementApi, subscribe: Subscribe
) -> None:
    subscribe("tv", "firehose")
    subscribe("watcher", f"image:{IMG2}")
    real = ConnectionStore.subscribers

    def flaky(self: ConnectionStore, topic: str) -> list[str]:
        if topic == f"image:{IMG2}":
            raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "x"}}, "Query")
        return real(self, topic)

    monkeypatch.setattr(ConnectionStore, "subscribers", flaky)
    records = [
        record(10, "MODIFY", ddb_image(IMG, "DONE"), ddb_image(IMG, "PROCESSING")),
        record(11, "MODIFY", ddb_image(IMG2, "DONE"), ddb_image(IMG2, "PROCESSING")),
        record(12, "MODIFY", ddb_image(IMG, "REJECTED"), ddb_image(IMG, "PROCESSING")),
    ]
    result = run(records)
    assert result == {"batchItemFailures": [{"itemIdentifier": "11"}]}
    # Record 10 was published before the failure, so the firehose still got its summary.
    assert api.to("tv")[0]["counts"] == {"done": 1}


def test_firehose_lookup_failure_does_not_fail_the_batch(
    monkeypatch: pytest.MonkeyPatch, api: FakeManagementApi, subscribe: Subscribe
) -> None:
    subscribe("watcher", f"image:{IMG}")
    real = ConnectionStore.subscribers

    def flaky(self: ConnectionStore, topic: str) -> list[str]:
        if topic == "firehose":
            raise ClientError({"Error": {"Code": "InternalServerError", "Message": "x"}}, "Query")
        return real(self, topic)

    monkeypatch.setattr(ConnectionStore, "subscribers", flaky)
    assert run([record(1, "MODIFY", ddb_image(IMG, "DONE"), ddb_image(IMG, "PROCESSING"))]) == {"batchItemFailures": []}
    assert len(api.to("watcher")) == 1


def test_empty_batch_is_a_no_op(api: FakeManagementApi, table: Any) -> None:
    assert run([]) == {"batchItemFailures": []}
    assert broadcast.handler({}, CTX) == {"batchItemFailures": []}
    assert api.posts == []


def test_fanout_without_subscribers_sends_nothing(api: FakeManagementApi, table: Any) -> None:
    store = ConnectionStore(clients.dynamodb(), TABLE, 60)
    fan = Fanout(api, store)  # type: ignore[arg-type]
    assert fan.publish("firehose", {"type": "x"}).sent == 0
    assert fan.send([], {"type": "x"}).sent == 0
