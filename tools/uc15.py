"""Shared helpers for operator tools: stack outputs, UUIDv7, generated test images."""

from __future__ import annotations

import io
import json
import os
import subprocess
import time
import uuid
from functools import cache
from pathlib import Path
from typing import Any

import boto3
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
GPS = {1: "N", 2: (12.0, 58.0, 30.0), 3: "E", 4: (77.0, 35.0, 40.0)}


@cache
def stack_outputs(env: str) -> dict[str, Any]:
    """The env root's `stack` output (terraform must be initialised for the env).

    With UC15_OUTPUTS_SOURCE=ssm (CI), read the names-only view `/uc15/<env>/ci/outputs` instead (ADR-033).
    """
    if os.environ.get("UC15_OUTPUTS_SOURCE") == "ssm":
        value = boto3.client("ssm").get_parameter(Name=f"/uc15/{env}/ci/outputs")["Parameter"]["Value"]
        ssm_data: dict[str, Any] = json.loads(value)
        return ssm_data
    out = subprocess.run(
        ["terraform", f"-chdir={ROOT / 'infra' / 'envs' / env}", "output", "-json", "stack"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    data: dict[str, Any] = json.loads(out)
    return data


def uuid7(now_ms: int | None = None) -> str:
    """RFC 9562 UUIDv7 (same layout as the worker's thumbnailer.ids.uuid7)."""
    ms = now_ms if now_ms is not None else time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms & 0xFFFF_FFFF_FFFF) << 80 | 0x7 << 76 | ((rand >> 62) & 0xFFF) << 64 | 0b10 << 62
    return str(uuid.UUID(int=value | (rand & ((1 << 62) - 1))))


def jpeg_with_gps(size: tuple[int, int] = (1600, 1200), seed: int = 0) -> bytes:
    """A JPEG with EXIF GPS + camera tags, so stripping can be proven on the outputs."""
    image = Image.new("RGB", size, ((seed * 37) % 256, 90, 200))
    for x in range(0, size[0], 40):
        image.paste(((seed * 11 + x) % 256, 200, 40), (x, 0, x + 12, size[1]))
    exif = Image.Exif()
    exif[0x010F] = "UC15-Smoke"
    exif.get_ifd(0x8825).update(GPS)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=88, exif=exif.tobytes())
    return buffer.getvalue()


TERMINAL = frozenset({"DONE", "REJECTED", "FAILED"})


def run_counts(table: Any, run_id: str) -> dict[str, int]:
    """Ledger items of one run by status (GSI by_run; eventually consistent)."""
    counts: dict[str, int] = {}
    kwargs: dict[str, Any] = {
        "IndexName": "by_run",
        "KeyConditionExpression": "run_id = :r",
        "ExpressionAttributeValues": {":r": run_id},
        "ProjectionExpression": "#s",
        "ExpressionAttributeNames": {"#s": "status"},
    }
    while True:
        page = table.query(**kwargs)
        for item in page["Items"]:
            counts[str(item["status"])] = counts.get(str(item["status"]), 0) + 1
        if "LastEvaluatedKey" not in page:
            return counts
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def queue_depth(sqs: Any, url: str) -> tuple[int, int]:
    """(visible, in flight) for a queue."""
    attrs = sqs.get_queue_attributes(
        QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
    )["Attributes"]
    return int(attrs["ApproximateNumberOfMessages"]), int(attrs["ApproximateNumberOfMessagesNotVisible"])
