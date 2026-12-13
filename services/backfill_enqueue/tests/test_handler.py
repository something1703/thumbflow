from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError
from conftest import FakeContext
from helpers import BUCKET, KEY, batch_event, task

from backfill_enqueue import app, tasks
from backfill_enqueue.config import load_settings


def messages(sqs: Any, url: str) -> list[dict[str, Any]]:
    out = sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10, WaitTimeSeconds=0).get("Messages", [])
    return [json.loads(m["Body"]) for m in out]


def client_error(code: str, status: int = 400) -> ClientError:
    return ClientError(
        {"Error": {"Code": code, "Message": "x"}, "ResponseMetadata": {"HTTPStatusCode": status}}, "SendMessage"
    )


def test_task_becomes_shape_d_message(queue: tuple[Any, str], context: FakeContext) -> None:
    sqs, url = queue
    out = app.handler(batch_event(task(), user_arguments={"spec_version": "2"}), context)  # type: ignore[arg-type]

    assert out["invocationSchemaVersion"] == "2.0"
    assert out["treatMissingKeysAs"] == "PermanentFailure"
    assert out["invocationId"] == "inv-1"
    [result] = out["results"]
    assert result["taskId"] == "task-1" and result["resultCode"] == "Succeeded" and result["resultString"]
    [body] = messages(sqs, url)
    assert body["type"] == "backfill" and body["schema"] == 1 and body["spec_version"] == 2
    assert (body["bucket"], body["key"], body["job_id"], body["task_id"]) == (BUCKET, KEY, "job-123", "task-1")
    assert body["version_id"] == "test-version-0001"


def test_default_spec_version_comes_from_settings(
    queue: tuple[Any, str], context: FakeContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    sqs, url = queue
    monkeypatch.setenv("DEFAULT_SPEC_VERSION", "3")
    app.handler(batch_event(task()), context)  # type: ignore[arg-type]
    assert messages(sqs, url)[0]["spec_version"] == 3


def test_several_tasks_each_get_a_result(queue: tuple[Any, str], context: FakeContext) -> None:
    sqs, url = queue
    event = batch_event(task(task_id="a"), task(key="thumbnails/x.webp", task_id="b"), task(task_id="c"))
    out = app.handler(event, context)  # type: ignore[arg-type]
    assert [(r["taskId"], r["resultCode"]) for r in out["results"]] == [
        ("a", "Succeeded"),
        ("b", "PermanentFailure"),
        ("c", "Succeeded"),
    ]
    assert len(messages(sqs, url)) == 2


def test_bad_input_is_permanent_and_nothing_is_sent(queue: tuple[Any, str], context: FakeContext) -> None:
    sqs, url = queue
    bad = task()
    bad["s3BucketArn"] = "garbage"
    out = app.handler(batch_event(bad), context)  # type: ignore[arg-type]
    [result] = out["results"]
    assert result["resultCode"] == "PermanentFailure" and "s3BucketArn" in result["resultString"]
    assert messages(sqs, url) == []


def test_bad_spec_version_argument_fails_every_task_permanently(queue: tuple[Any, str], context: FakeContext) -> None:
    sqs, url = queue
    out = app.handler(batch_event(task(), user_arguments={"spec_version": "two"}), context)  # type: ignore[arg-type]
    assert out["results"][0]["resultCode"] == "PermanentFailure" and "spec_version" in out["results"][0]["resultString"]
    assert messages(sqs, url) == []


def test_unsupported_schema_version_is_permanent_and_echoed(queue: tuple[Any, str], context: FakeContext) -> None:
    out = app.handler(batch_event(task(), version="1.0"), context)  # type: ignore[arg-type]
    assert out["invocationSchemaVersion"] == "1.0"
    assert out["results"][0]["resultCode"] == "PermanentFailure"


def test_unanswerable_events_raise(queue: tuple[Any, str], context: FakeContext) -> None:
    with pytest.raises(tasks.InvalidInvocation):
        app.handler({"hello": "world"}, context)  # type: ignore[arg-type]
    with pytest.raises(tasks.InvalidInvocation):
        app.handler(batch_event({"s3Key": KEY}), context)  # type: ignore[arg-type]


def test_empty_task_list(queue: tuple[Any, str], context: FakeContext) -> None:
    assert app.handler(batch_event(), context)["results"] == []  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "error",
    [
        client_error("ThrottlingException"),
        client_error("RequestThrottled", 400),
        client_error("AWS.SimpleQueueService.KmsThrottled", 400),
        client_error("SomethingNew", 503),
        client_error("TooManyRequests", 429),
        EndpointConnectionError(endpoint_url="https://sqs.ap-south-1.amazonaws.com"),
        ConnectTimeoutError(endpoint_url="https://sqs.ap-south-1.amazonaws.com"),
    ],
)
def test_throttling_and_network_errors_are_temporary(
    queue: tuple[Any, str], context: FakeContext, error: Exception
) -> None:
    with patch.object(app._sqs(), "send_message", side_effect=error):
        out = app.handler(batch_event(task()), context)  # type: ignore[arg-type]
    assert out["results"][0]["resultCode"] == "TemporaryFailure"


@pytest.mark.parametrize("error", [client_error("AccessDenied", 403), client_error("InvalidParameterValue", 400)])
def test_other_client_errors_are_permanent(queue: tuple[Any, str], context: FakeContext, error: Exception) -> None:
    with patch.object(app._sqs(), "send_message", side_effect=error):
        out = app.handler(batch_event(task()), context)  # type: ignore[arg-type]
    assert out["results"][0]["resultCode"] == "PermanentFailure"
    assert error.response["Error"]["Code"] in out["results"][0]["resultString"]  # type: ignore[attr-defined]


def test_missing_queue_is_permanent(
    queue: tuple[Any, str], context: FakeContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    sqs, url = queue
    sqs.delete_queue(QueueUrl=url)
    out = app.handler(batch_event(task()), context)  # type: ignore[arg-type]
    assert out["results"][0]["resultCode"] == "PermanentFailure"


def test_one_throttled_task_does_not_poison_the_others(queue: tuple[Any, str], context: FakeContext) -> None:
    sqs, url = queue
    real = app._sqs().send_message
    calls = {"n": 0}

    def flaky(**kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 2:
            raise client_error("ThrottlingException")
        return real(**kwargs)

    with patch.object(app._sqs(), "send_message", side_effect=flaky):
        out = app.handler(batch_event(task(task_id="a"), task(task_id="b"), task(task_id="c")), context)  # type: ignore[arg-type]
    assert [r["resultCode"] for r in out["results"]] == ["Succeeded", "TemporaryFailure", "Succeeded"]
    assert len(messages(sqs, url)) == 2


def test_settings_require_a_queue_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QUEUE_URL", raising=False)
    with pytest.raises(ValueError, match="queue_url"):
        load_settings()
    monkeypatch.setenv("QUEUE_URL", "not-a-url")
    with pytest.raises(ValueError, match="queue_url"):
        load_settings()


def test_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUEUE_URL", "https://sqs.ap-south-1.amazonaws.com/123456789012/q")
    monkeypatch.delenv("DEFAULT_SPEC_VERSION", raising=False)
    assert load_settings().default_spec_version == 2
