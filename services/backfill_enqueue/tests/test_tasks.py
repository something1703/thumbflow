from __future__ import annotations

import json

import pytest
from helpers import BUCKET, KEY, batch_event, task
from hypothesis import given
from hypothesis import strategies as st

from backfill_enqueue import tasks


def test_parse_task_happy_path() -> None:
    parsed = tasks.parse_task(task())
    assert parsed == tasks.Task("task-1", BUCKET, KEY, "test-version-0001")


def test_key_is_url_decoded() -> None:
    parsed = tasks.parse_task(task(key="uploads%2Fa+b%2Foriginal.jpg"))
    assert parsed.key == "uploads/a b/original.jpg"


@pytest.mark.parametrize("version", [None, ""])
def test_missing_version_id_becomes_none(version: str | None) -> None:
    assert tasks.parse_task(task(version=version)).version_id is None


@pytest.mark.parametrize(
    "key",
    [
        "",
        "uploads/",
        "uploads/folder/",
        "thumbnails/t/x.webp",
        "t/uploads/x.jpg",
        "uploads/a\x00b.jpg",
        "uploads/" + "x" * 1100,
    ],
)
def test_bad_keys_are_rejected(key: str) -> None:
    with pytest.raises(tasks.BadTask):
        tasks.parse_task(task(key=key))


@pytest.mark.parametrize(
    "arn", ["", "not-an-arn", "arn:aws:s3:::UPPER", "arn:aws:s3:::b/with/path", "arn:aws:sqs:::queue", None, 7]
)
def test_bad_bucket_arns_are_rejected(arn: object) -> None:
    raw = task()
    raw["s3BucketArn"] = arn
    with pytest.raises(tasks.BadTask):
        tasks.parse_task(raw)


def test_bad_task_shapes_are_rejected() -> None:
    for raw in ("nope", None, 3, [], {"taskId": "t"}):
        with pytest.raises((tasks.BadTask, tasks.InvalidInvocation)):
            tasks.parse_task(raw)
    with pytest.raises(tasks.BadTask):
        tasks.parse_task({**task(), "s3VersionId": 12})


def test_task_without_id_cannot_be_answered() -> None:
    with pytest.raises(tasks.InvalidInvocation):
        tasks.task_id_of({"s3Key": KEY})
    with pytest.raises(tasks.InvalidInvocation):
        tasks.task_id_of("x")


@pytest.mark.parametrize(
    "event", [None, [], {}, {"invocationSchemaVersion": "2.0"}, {"invocationSchemaVersion": "2.0", "invocationId": "i"}]
)
def test_invalid_invocations(event: object) -> None:
    with pytest.raises(tasks.InvalidInvocation):
        tasks.parse_invocation(event)


def test_invocation_fields() -> None:
    inv = tasks.parse_invocation(batch_event(task(), user_arguments={"spec_version": "2"}))
    assert (inv.schema_version, inv.invocation_id, inv.job_id) == ("2.0", "inv-1", "job-123")
    assert inv.user_arguments == {"spec_version": "2"} and len(inv.tasks) == 1


def test_job_without_user_arguments() -> None:
    event = batch_event(task())
    event["job"] = "garbage"
    inv = tasks.parse_invocation(event)
    assert inv.user_arguments == {} and inv.job_id == ""


@pytest.mark.parametrize(("args", "expected"), [({}, 5), ({"spec_version": "2"}, 2), ({"spec_version": "1000"}, 1000)])
def test_spec_version(args: dict[str, str], expected: int) -> None:
    assert tasks.parse_spec_version(args, default=5) == expected


@pytest.mark.parametrize("bad", ["0", "-1", "x", "2.5", "1001", "", " 2", "٣"])
def test_bad_spec_versions(bad: str) -> None:
    with pytest.raises(tasks.BadTask):
        tasks.parse_spec_version({"spec_version": bad}, default=2)


def test_message_is_contract_shape_d() -> None:
    body = json.loads(tasks.build_message(tasks.parse_task(task()), spec_version=2, job_id="job-123"))
    assert body == {
        "type": "backfill",
        "schema": 1,
        "bucket": BUCKET,
        "key": KEY,
        "version_id": "test-version-0001",
        "spec_version": 2,
        "job_id": "job-123",
        "task_id": "task-1",
    }


@given(st.text(max_size=200))
def test_parse_task_never_raises_anything_but_bad_task(key: str) -> None:
    try:
        parsed = tasks.parse_task(task(key=key))
    except tasks.BadTask:
        return
    assert parsed.key.startswith("uploads/") and not parsed.key.endswith("/")
