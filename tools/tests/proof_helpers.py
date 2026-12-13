"""Shared moto fixtures for the proof tooling tests: a miniature UC15 stack."""

from __future__ import annotations

from typing import Any

import boto3

import recorder
from runlib import Targets

REGION = "ap-south-1"
ENV_VARS = {
    "AWS_ACCESS_KEY_ID": "testing",
    "AWS_SECRET_ACCESS_KEY": "testing",
    "AWS_DEFAULT_REGION": REGION,
}


def stack_output(urls: dict[str, str], dlq_urls: dict[str, str]) -> dict[str, Any]:
    """The shape of `terraform output stack` that Targets reads."""
    return {
        "name_prefix": "uc15-dev",
        "cluster_name": "uc15-dev",
        "table_name": "uc15-dev-images",
        "bucket_names": {"runs": "uc15-dev-runs", "thumbnails": "uc15-dev-thumbs", "site": "uc15-dev-site"},
        "queue_urls": urls,
        "dlq_urls": dlq_urls,
        "worker_services": {
            "live": {"service_name": "uc15-dev-worker-live", "task_family": "uc15-dev-worker-live"},
            "backfill": {
                "service_name": "uc15-dev-worker-backfill",
                "task_family": "uc15-dev-worker-backfill",
            },
        },
        "settings": {
            "region": REGION,
            "scaling_mode": "step_visible",
            "malware_gate": False,
            "chaos_hooks": False,
            "private_networking": False,
            "max_tasks_live": 10,
            "max_tasks_backfill": 2,
        },
        "network": {"public_subnet_ids": ["subnet-a"], "worker_sg_id": "sg-1"},
        "site_url": "https://d111.cloudfront.net",
    }


def build_stack(*, with_services: bool = False) -> Targets:
    """Create the queues, buckets, table (and optionally the ECS cluster and services) inside mock_aws."""
    sqs = boto3.client("sqs", region_name=REGION)
    urls: dict[str, str] = {}
    dlq_urls: dict[str, str] = {}
    for lane in ("live", "backfill"):
        urls[lane] = sqs.create_queue(QueueName=f"uc15-dev-{lane}")["QueueUrl"]
        dlq_urls[lane] = sqs.create_queue(QueueName=f"uc15-dev-{lane}-dlq")["QueueUrl"]
    s3 = boto3.client("s3", region_name=REGION)
    for bucket in ("uc15-dev-runs", "uc15-dev-thumbs", "uc15-dev-site"):
        s3.create_bucket(Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": REGION})
    boto3.client("dynamodb", region_name=REGION).create_table(
        TableName="uc15-dev-images",
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[
            {"AttributeName": "image_id", "AttributeType": "S"},
            {"AttributeName": "run_id", "AttributeType": "S"},
            {"AttributeName": "created_at", "AttributeType": "S"},
        ],
        KeySchema=[{"AttributeName": "image_id", "KeyType": "HASH"}],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "by_run",
                "KeySchema": [
                    {"AttributeName": "run_id", "KeyType": "HASH"},
                    {"AttributeName": "created_at", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    )
    if with_services:
        ecs = boto3.client("ecs", region_name=REGION)
        ecs.create_cluster(clusterName="uc15-dev")
        for lane in ("live", "backfill"):
            ecs.register_task_definition(
                family=f"uc15-dev-worker-{lane}",
                cpu="512",
                memory="1024",
                containerDefinitions=[{"name": "worker", "image": "x", "memory": 128}],
            )
            ecs.create_service(
                cluster="uc15-dev",
                serviceName=f"uc15-dev-worker-{lane}",
                taskDefinition=f"uc15-dev-worker-{lane}",
                desiredCount=0,
            )
    return Targets.from_outputs("dev", stack_output(urls, dlq_urls))


def ledger_item(image_id: str, run_id: str, status: str, **extra: Any) -> dict[str, Any]:
    return {
        "image_id": image_id,
        "run_id": run_id,
        "created_at": "2026-12-14T10:00:00.000Z",
        "status": status,
        **extra,
    }


def done_item(image_id: str, run_id: str, spec: int = 1) -> dict[str, Any]:
    names = ["sm.webp", "sm.jpg", "md.webp", "md.jpg", "lg.webp", "lg.jpg"]
    if spec == 2:
        names += ["xl.webp", "xl.jpg"]
    outputs = {n: {"key": f"t/{image_id}/v{spec}/{n}", "bytes": 100, "w": 10, "h": 10} for n in names}
    return ledger_item(image_id, run_id, "DONE", spec_version=spec, outputs=outputs)


PRICING = {"fargate_arm_vcpu_hour": 0.04, "fargate_arm_gb_hour": 0.004, "spot_discount_assumed": 0.7}


def sample(t: int, **n: int) -> dict[str, Any]:
    """A recorder sample; keywords: visible, in_flight, desired, running, pending, dlq (all default 0)."""
    visible, in_flight, desired, running, pending, dlq = (
        n.pop(k, 0) for k in ("visible", "in_flight", "desired", "running", "pending", "dlq")
    )
    assert not n, f"unknown sample fields {sorted(n)}"
    return {
        "t": t,
        "live": {"visible": visible, "in_flight": in_flight},
        "backfill": {"visible": 0, "in_flight": 0},
        "dlq": {"live": dlq, "backfill": 0},
        "svc": {
            "live": {"desired": desired, "running": running, "pending": pending},
            "backfill": {"desired": 0, "running": 0, "pending": 0},
        },
    }


def row(status: str = "DONE", **fields: Any) -> dict[str, Any]:
    base = {c: "" for c in recorder.IMAGES_CSV_COLUMNS}
    base.update(image_id="x", status=status, **fields)
    return base


def burst_timeline() -> dict[str, Any]:
    """Burst at +10 s, alarm at +71 s, first task running at +100 s, empty at +130 s, back to 0 at +190 s."""
    samples = [sample(0), sample(10_000, visible=5000)]
    samples += [sample(70_000, visible=4000, in_flight=0), sample(72_000, visible=4000, desired=1, pending=1)]
    samples += [sample(100_000, visible=2000, in_flight=20, desired=4, running=4)]
    samples += [
        sample(130_000, desired=4, running=4),
        sample(150_000, desired=4, running=4),
        sample(190_000, desired=0, running=0),
        sample(200_000),
    ]
    events = [
        {"t": 71_000, "kind": "alarm", "name": "uc15-dev-live-visible", "state": "ALARM", "from": "OK"},
        {"t": 72_000, "kind": "scale", "lane": "live", "from": 0, "to": 4},
        {"t": 100_000, "kind": "task", "state": "RUNNING", "task": "a", "capacity": "FARGATE_SPOT"},
    ]
    return {
        "run_id": "e2-burst-01",
        "experiment": "E2",
        "started_at": "2026-12-14T10:00:00.000Z",
        "ended_at": "2026-12-14T10:03:20.000Z",
        "params": {"worker_concurrency": 2, "shape": "burst"},
        "samples": samples,
        "events": events,
        "images": {"accepted": 5000},
        "latency_ms": {},
        "cost": {},
    }
