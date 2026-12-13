"""Event builders shared by the tests."""

from __future__ import annotations

from typing import Any

BUCKET = "uc15-test-originals-123456789012"
KEY = "uploads/0193a7e4-7c11-7a2b-9d3e-1f2a3b4c5d6e/original.jpg"


def batch_event(
    *tasks: dict[str, Any], user_arguments: dict[str, str] | None = None, version: str = "2.0"
) -> dict[str, Any]:
    job: dict[str, Any] = {"id": "job-123"}
    if user_arguments is not None:
        job["userArguments"] = user_arguments
    return {"invocationSchemaVersion": version, "invocationId": "inv-1", "job": job, "tasks": list(tasks)}


def task(
    key: str = KEY,
    version: str | None = "test-version-0001",
    task_id: str = "task-1",
    bucket: str = BUCKET,
) -> dict[str, Any]:
    return {"taskId": task_id, "s3Key": key, "s3VersionId": version, "s3BucketArn": f"arn:aws:s3:::{bucket}"}
