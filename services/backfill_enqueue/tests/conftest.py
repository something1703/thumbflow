from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import boto3
import pytest
from moto import mock_aws

os.environ.setdefault("POWERTOOLS_TRACE_DISABLED", "1")
os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "UC15/Pipeline")


class FakeContext:
    function_name = "uc15-test-backfill-enqueue"
    memory_limit_in_mb = 128
    invoked_function_arn = "arn:aws:lambda:ap-south-1:123456789012:function:uc15-test-backfill-enqueue"
    aws_request_id = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def context() -> FakeContext:
    return FakeContext()


@pytest.fixture
def queue(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Any, str]]:
    for name, value in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": "ap-south-1",
    }.items():
        monkeypatch.setenv(name, value)
    with mock_aws():
        sqs = boto3.client("sqs", region_name="ap-south-1")
        url = sqs.create_queue(QueueName="uc15-test-backfill")["QueueUrl"]
        monkeypatch.setenv("QUEUE_URL", url)
        from backfill_enqueue import app

        app._sqs.cache_clear()
        yield sqs, url
        app._sqs.cache_clear()
