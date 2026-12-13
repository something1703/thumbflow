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


def test_scaling_mode_from_policy_types() -> None:
    assert status.scaling_mode({"StepScaling"}) == "step_visible"
    assert status.scaling_mode({"TargetTrackingScaling", "StepScaling"}) == "backlog_per_task"
    assert status.scaling_mode(set()) == "none"


def test_service_rows_report_counts_bounds_mode_and_missing(
    aws: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # moto does not implement describe_scaling_activities
    monkeypatch.setattr(
        status, "last_activity", lambda _aas, _resource: "12:00:00 Successful: Setting desired count to 0."
    )
    ecs = boto3.client("ecs", region_name="ap-south-1")
    aas = boto3.client("application-autoscaling", region_name="ap-south-1")
    ecs.create_cluster(clusterName="uc15-dev")
    ecs.register_task_definition(
        family="w", containerDefinitions=[{"name": "worker", "image": "x:sha-1", "memory": 512}]
    )
    ecs.create_service(
        cluster="uc15-dev", serviceName="uc15-dev-worker-live", taskDefinition="w", desiredCount=0
    )
    resource = "service/uc15-dev/uc15-dev-worker-live"
    aas.register_scalable_target(
        ServiceNamespace="ecs",
        ResourceId=resource,
        ScalableDimension="ecs:service:DesiredCount",
        MinCapacity=0,
        MaxCapacity=10,
    )
    aas.put_scaling_policy(
        PolicyName="out",
        ServiceNamespace="ecs",
        ResourceId=resource,
        ScalableDimension="ecs:service:DesiredCount",
        PolicyType="StepScaling",
        StepScalingPolicyConfiguration={
            "AdjustmentType": "ChangeInCapacity",
            "StepAdjustments": [{"MetricIntervalLowerBound": 0, "ScalingAdjustment": 1}],
        },
    )

    rows = {r.name: r for r in status.service_rows(ecs, aas, "uc15-dev")}

    live = rows["uc15-dev-worker-live"]
    assert (live.desired, live.running, live.bounds, live.mode) == (0, 0, "0..10", "step_visible")
    assert live.last_activity.endswith("desired count to 0.")
    assert rows["uc15-dev-worker-backfill"].desired == -1


def test_render_includes_services_and_flags_failed_rollout() -> None:
    services = [
        status.ServiceRow(
            "uc15-dev-worker-live",
            4,
            3,
            1,
            "IN_PROGRESS",
            "0..10",
            "step_visible",
            "16:00:00 Successful: Setting desired count to 4.",
        ),
        status.ServiceRow("uc15-dev-worker-backfill", 0, 0, 0, "FAILED", "0..4", "step_visible", "-"),
    ]
    lines = status.render("dev", [], [], services).splitlines()

    assert any(
        line.startswith("  uc15-dev-worker-live") and "step_visible" in line and "desired count to 4" in line
        for line in lines
    )
    assert any(line.startswith("! uc15-dev-worker-backfill") for line in lines)
