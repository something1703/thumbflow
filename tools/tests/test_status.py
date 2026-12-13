from __future__ import annotations

from collections.abc import Iterator

import boto3
import pytest
from moto import mock_aws

import status


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for k, v in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": "ap-south-1",
    }.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        yield


def test_reports_every_lane_and_marks_missing_queue(aws: None) -> None:
    sqs = boto3.client("sqs", region_name="ap-south-1")
    for lane in ("live", "live-dlq", "backfill"):
        sqs.create_queue(QueueName=f"uc15-dev-{lane}")
    url = sqs.get_queue_url(QueueName="uc15-dev-live")["QueueUrl"]
    sqs.send_message(QueueUrl=url, MessageBody="x")
    sqs.send_message(QueueUrl=url, MessageBody="y")

    rows = {r.name: r for r in status.queue_rows(sqs, "uc15-dev")}

    assert list(rows) == ["uc15-dev-live", "uc15-dev-live-dlq", "uc15-dev-backfill", "uc15-dev-backfill-dlq"]
    assert rows["uc15-dev-live"].visible == 2
    assert rows["uc15-dev-backfill-dlq"].visible == -1


def test_only_project_alarms_sorted(aws: None) -> None:
    cw = boto3.client("cloudwatch", region_name="ap-south-1")
    for name in ("uc15-dev-live-oldest-age", "uc15-dev-backfill-dlq-not-empty", "someone-else"):
        cw.put_metric_alarm(
            AlarmName=name,
            Namespace="AWS/SQS",
            MetricName="ApproximateNumberOfMessagesVisible",
            Statistic="Maximum",
            Period=60,
            EvaluationPeriods=1,
            Threshold=0,
            ComparisonOperator="GreaterThanThreshold",
        )

    names = [a.name for a in status.alarm_rows(cw, "uc15-dev")]

    assert names == ["uc15-dev-backfill-dlq-not-empty", "uc15-dev-live-oldest-age"]


def test_render_flags_attention_states() -> None:
    queues = [
        status.QueueRow("uc15-dev-live", 1204, 40, 0),
        status.QueueRow("uc15-dev-live-dlq", 3, 0, 0),
        status.QueueRow("uc15-dev-backfill-dlq", -1, -1, -1),
    ]
    alarms = [status.AlarmRow("uc15-dev-live-dlq-not-empty", "ALARM", "2026-12-13 10:00:00")]

    lines = status.render("dev", queues, alarms).splitlines()

    assert any(line.startswith("  uc15-dev-live ") and "1,204" in line for line in lines)
    assert any(line.startswith("! uc15-dev-live-dlq") for line in lines)
    assert any(line.startswith("! uc15-dev-backfill-dlq") and "missing" in line for line in lines)
    assert any(line.startswith("! uc15-dev-live-dlq-not-empty") for line in lines)
