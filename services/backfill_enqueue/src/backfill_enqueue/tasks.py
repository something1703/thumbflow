"""Pure parsing and message building for S3 Batch Operations invocation schema 2.0 (no AWS calls).

Event (one task per invocation in practice, handled as a list):
  {"invocationSchemaVersion": "2.0", "invocationId": "...",
   "job": {"id": "...", "userArguments": {"spec_version": "2"}},
   "tasks": [{"taskId": "...", "s3Key": "<url-encoded>", "s3VersionId": "..."|null,
              "s3BucketArn": "arn:aws:s3:::name"}]}
Result codes: Succeeded | TemporaryFailure (Batch Operations retries) | PermanentFailure (reported, never retried).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote_plus

SUPPORTED_SCHEMA = "2.0"
KEY_PREFIX = "uploads/"
MAX_KEY_BYTES = 1024
SPEC_VERSION_MAX = 1000
BUCKET_ARN = re.compile(r"^arn:aws[a-z-]*:s3:::([a-z0-9][a-z0-9.-]{1,61}[a-z0-9])$")
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

SUCCEEDED = "Succeeded"
TEMPORARY_FAILURE = "TemporaryFailure"
PERMANENT_FAILURE = "PermanentFailure"


class InvalidInvocation(ValueError):
    """The event is not a Batch Operations invocation we can answer (no taskIds to report against)."""


class BadTask(ValueError):
    """One task carries input that can never succeed: reported as PermanentFailure."""


@dataclass(frozen=True)
class Invocation:
    schema_version: str
    invocation_id: str
    job_id: str
    user_arguments: dict[str, str]
    tasks: list[Any]


@dataclass(frozen=True)
class Task:
    task_id: str
    bucket: str
    key: str
    version_id: str | None


def parse_invocation(event: object) -> Invocation:
    if not isinstance(event, dict):
        raise InvalidInvocation("event is not an object")
    schema = event.get("invocationSchemaVersion")
    invocation_id = event.get("invocationId")
    tasks = event.get("tasks")
    if not isinstance(schema, str) or not isinstance(invocation_id, str) or not invocation_id:
        raise InvalidInvocation("missing invocationSchemaVersion or invocationId")
    if not isinstance(tasks, list):
        raise InvalidInvocation("missing tasks")
    job = event.get("job")
    job = job if isinstance(job, dict) else {}
    raw_args = job.get("userArguments")
    args = {str(k): str(v) for k, v in raw_args.items()} if isinstance(raw_args, dict) else {}
    return Invocation(
        schema_version=schema,
        invocation_id=invocation_id,
        job_id=str(job.get("id") or ""),
        user_arguments=args,
        tasks=tasks,
    )


def task_id_of(raw: object) -> str:
    """The taskId to answer with; a task without one cannot be answered at all."""
    task_id = raw.get("taskId") if isinstance(raw, dict) else None
    if not isinstance(task_id, str) or not task_id:
        raise InvalidInvocation("task without taskId")
    return task_id


def parse_spec_version(args: dict[str, str], default: int) -> int:
    """`spec_version` job argument (string, set by tools/backfill_manifest) or the function's default."""
    raw = args.get("spec_version")
    if raw is None:
        return default
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= SPEC_VERSION_MAX:
        raise BadTask(f"spec_version must be an integer 1..{SPEC_VERSION_MAX}, got {raw!r}")
    return int(raw)


def parse_task(raw: object) -> Task:
    if not isinstance(raw, dict):
        raise BadTask("task is not an object")
    task_id = task_id_of(raw)
    arn = raw.get("s3BucketArn")
    match = BUCKET_ARN.match(arn) if isinstance(arn, str) else None
    if match is None:
        raise BadTask(f"s3BucketArn is not a bucket ARN: {arn!r}")
    raw_key = raw.get("s3Key")
    if not isinstance(raw_key, str) or not raw_key:
        raise BadTask("s3Key is missing")
    key = unquote_plus(raw_key)  # Batch Operations URL-encodes keys (our own keys never need it)
    if not key.startswith(KEY_PREFIX) or key.endswith("/") or len(key) == len(KEY_PREFIX):
        raise BadTask(f"key must be an object under {KEY_PREFIX}, got {key!r}")
    if len(key.encode()) > MAX_KEY_BYTES or CONTROL_CHARS.search(key):
        raise BadTask("key is too long or contains control characters")
    version = raw.get("s3VersionId")
    if version is not None and (not isinstance(version, str) or len(version) > MAX_KEY_BYTES):
        raise BadTask("s3VersionId must be a string or null")
    return Task(task_id=task_id, bucket=match.group(1), key=key, version_id=version or None)


def build_message(task: Task, *, spec_version: int, job_id: str) -> str:
    """Queue message shape D (contracts §4)."""
    return json.dumps(
        {
            "type": "backfill",
            "schema": 1,
            "bucket": task.bucket,
            "key": task.key,
            "version_id": task.version_id,
            "spec_version": spec_version,
            "job_id": job_id,
            "task_id": task.task_id,
        },
        separators=(",", ":"),
    )
