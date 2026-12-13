"""Who am I: task ARN / AZ from the ECS metadata endpoint v4, capacity provider via DescribeTasks (once)."""

from __future__ import annotations

import json
import platform
import urllib.request
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from thumbnailer import logging as jlog

if TYPE_CHECKING:
    from mypy_boto3_ecs import ECSClient

log = jlog.get(__name__)


@dataclass(frozen=True)
class TaskInfo:
    task_arn: str
    task_id: str
    cluster: str | None
    az: str | None
    capacity: str | None
    arch: str
    image_digest: str | None = None

    def as_fields(self) -> dict[str, str]:
        fields = {"worker_task": self.task_id, "worker_arch": self.arch}
        if self.az:
            fields["worker_az"] = self.az
        if self.capacity:
            fields["worker_capacity"] = self.capacity
        return fields


def machine_arch() -> str:
    machine = platform.machine().lower()
    return {"aarch64": "arm64", "arm64": "arm64", "x86_64": "x86_64", "amd64": "x86_64"}.get(machine, machine)


def _get_json(url: str, timeout: float = 2.0) -> dict[str, Any]:
    if not url.startswith("http://"):  # the ECS metadata endpoint is link-local HTTP only
        raise ValueError(f"unexpected metadata URL {url!r}")
    with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - scheme checked above
        data: dict[str, Any] = json.loads(response.read())
        return data


def discover(metadata_uri: str | None, ecs: ECSClient | None) -> TaskInfo:
    if not metadata_uri:
        local = f"local-{uuid.uuid4().hex[:8]}"
        return TaskInfo(task_arn=local, task_id=local, cluster=None, az=None, capacity="local", arch=machine_arch())
    task = _get_json(f"{metadata_uri}/task")
    container = _get_json(metadata_uri)
    arn = str(task.get("TaskARN", ""))
    cluster = task.get("Cluster")
    capacity = None
    if ecs is not None and arn and cluster:
        try:
            described = ecs.describe_tasks(cluster=str(cluster), tasks=[arn])["tasks"]
            capacity = described[0].get("capacityProviderName") if described else None
        except Exception:  # capacity is informational only
            log.exception("describe_tasks_failed")
    return TaskInfo(
        task_arn=arn,
        task_id=arn.rsplit("/", 1)[-1],
        cluster=str(cluster) if cluster else None,
        az=task.get("AvailabilityZone"),
        capacity=capacity or task.get("LaunchType"),
        arch=machine_arch(),
        image_digest=container.get("ImageID"),
    )
