"""A moto-backed world: originals/thumbnails buckets, a live queue (+DLQ) and the images table."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import boto3

from tests.conftest import create_table
from thumbnailer.config import Settings
from thumbnailer.engine.vips import VipsEngine, configure
from thumbnailer.ids import uuid7
from thumbnailer.ledger import Ledger, iso, now_ms
from thumbnailer.metrics import Metrics
from thumbnailer.processor import Processor
from thumbnailer.protection import TaskProtection
from thumbnailer.runner import Runner
from thumbnailer.storage import Storage

REGION = "ap-south-1"


@dataclass
class World:
    s3: Any
    sqs: Any
    table: Any
    queue_url: str
    dlq_url: str
    settings: Settings
    metrics_out: io.StringIO

    def put(self, data: bytes, ext: str = "jpg", metadata: dict[str, str] | None = None) -> tuple[str, str, str]:
        image_id = uuid7()
        key = f"uploads/{image_id}/original.{ext}"
        resp = self.s3.put_object(Bucket="orig", Key=key, Body=data, Metadata=metadata or {})
        return image_id, key, resp["VersionId"]

    def s3_event(self, key: str, version_id: str, size: int) -> str:
        return json.dumps(
            {
                "Records": [
                    {
                        "eventVersion": "2.1",
                        "eventSource": "aws:s3",
                        "eventName": "ObjectCreated:Put",
                        "eventTime": iso(now_ms() - 1500),
                        "s3": {
                            "bucket": {"name": "orig"},
                            "object": {"key": key, "size": size, "versionId": version_id},
                        },
                    }
                ]
            }
        )

    def guardduty_event(
        self, key: str, version_id: str, status: str = "COMPLETED", result: str = "NO_THREATS_FOUND", ago_ms: int = 500
    ) -> str:
        """Shape C (02-contracts §4) as EventBridge delivers it to the queue."""
        return json.dumps(
            {
                "version": "0",
                "id": "evt-1",
                "detail-type": "GuardDuty Malware Protection Object Scan Result",
                "source": "aws.guardduty",
                "time": iso(now_ms() - ago_ms),
                "detail": {
                    "schemaVersion": "1.0",
                    "scanStatus": status,
                    "resourceType": "S3_OBJECT",
                    "s3ObjectDetails": {
                        "bucketName": "orig",
                        "objectKey": key,
                        "eTag": "e",
                        "versionId": version_id,
                        "s3Throttled": False,
                    },
                    "scanResultDetails": {"scanResultStatus": result, "threats": None},
                },
            }
        )

    def count_get_objects(self) -> list[str]:
        """Keys of every S3 GetObject call made from now on (the gate must never download unscanned objects)."""
        calls: list[str] = []
        self.s3.meta.events.register(
            "before-parameter-build.s3.GetObject", lambda params, **_: calls.append(params["Key"])
        )
        return calls

    def send(self, body: str) -> None:
        self.sqs.send_message(QueueUrl=self.queue_url, MessageBody=body)

    def receive(self, n: int = 10) -> list[dict[str, Any]]:
        return list(
            self.sqs.receive_message(
                QueueUrl=self.queue_url, MaxNumberOfMessages=n, WaitTimeSeconds=0, MessageSystemAttributeNames=["All"]
            ).get("Messages", [])
        )

    def visible(self) -> int:
        attrs = self.sqs.get_queue_attributes(QueueUrl=self.queue_url, AttributeNames=["All"])["Attributes"]
        return int(attrs["ApproximateNumberOfMessages"])

    def in_flight(self) -> int:
        attrs = self.sqs.get_queue_attributes(QueueUrl=self.queue_url, AttributeNames=["All"])["Attributes"]
        return int(attrs["ApproximateNumberOfMessagesNotVisible"])

    def item(self, image_id: str) -> dict[str, Any]:
        return dict(self.table.get_item(Key={"image_id": image_id}).get("Item", {}))

    def outcomes(self) -> list[str]:
        return [json.loads(line)["Outcome"] for line in self.metrics_out.getvalue().splitlines()]

    def processor(self, chaos: bool = False, max_bytes: int = 15_728_640) -> Processor:
        configure(True, 1)
        return Processor(
            Storage(self.s3, "thumbs", max_bytes),
            VipsEngine(50_000_000),
            max_bytes,
            self.settings.work_dir,
            chaos,
            {"worker_task": "t1", "worker_arch": "arm64"},
        )

    def runner(self, processor: Processor | None = None, **kw: Any) -> Runner:
        lease = (self.settings.visibility_timeout_s - self.settings.heartbeat_s) * 1000
        return Runner(
            self.settings,
            self.sqs,
            Ledger(self.table, lease),
            processor or self.processor(),
            Metrics("UC15/Pipeline", "live", self.metrics_out),
            TaskProtection(None, 10),
            "task-1",
            **kw,
        )


def make_world(tmp_path: Path, **overrides: Any) -> World:
    s3 = boto3.client("s3", region_name=REGION)
    for bucket in ("orig", "thumbs"):
        s3.create_bucket(Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": REGION})
    s3.put_bucket_versioning(Bucket="orig", VersioningConfiguration={"Status": "Enabled"})
    sqs = boto3.client("sqs", region_name=REGION)
    dlq = sqs.create_queue(QueueName="live-dlq")["QueueUrl"]
    dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    queue = sqs.create_queue(
        QueueName="live",
        Attributes={
            "VisibilityTimeout": "120",
            "RedrivePolicy": json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": 3}),
        },
    )["QueueUrl"]
    table = create_table(boto3.resource("dynamodb", region_name=REGION))
    settings = Settings(
        queue_url=queue,
        originals_bucket="orig",
        thumbnails_bucket="thumbs",
        table_name=table.name,
        heartbeat_file=str(tmp_path / "heartbeat"),
        work_dir=str(tmp_path / "work"),
        receive_wait_s=0,
        **overrides,
    )
    return World(s3, sqs, table, queue, dlq, settings, io.StringIO())
