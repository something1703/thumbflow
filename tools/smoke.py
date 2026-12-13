"""make smoke (v1, direct S3): one upload -> DONE ledger item, 6 outputs with contract headers, no GPS.

Usage: python tools/smoke.py --env dev [--timeout 420]
Exit 0 on success. Prints a JSON summary (the evidence) to stdout.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3

from uc15 import jpeg_with_gps, stack_outputs, uuid7

CACHE_CONTROL = "public, max-age=31536000, immutable"
EXPECTED = ["sm.webp", "sm.jpg", "md.webp", "md.jpg", "lg.webp", "lg.jpg"]
TERMINAL = {"DONE", "REJECTED", "FAILED"}


def log(message: str) -> None:
    sys.stderr.write(f"[smoke {time.strftime('%H:%M:%S')}] {message}\n")


def wait_for_terminal(table: Any, image_id: str, timeout_s: int) -> dict[str, Any]:
    deadline, last = time.monotonic() + timeout_s, None
    while time.monotonic() < deadline:
        item = table.get_item(Key={"image_id": image_id}, ConsistentRead=True).get("Item")
        status = item.get("status") if item else "absent"
        if status != last:
            log(f"status {status}")
            last = status
        if item and status in TERMINAL:
            return dict(item)
        time.sleep(3)
    raise TimeoutError(f"{image_id} not terminal after {timeout_s}s (last status {last})")


def plain(value: Any) -> Any:
    """DynamoDB values as JSON-friendly ones (Decimal -> int/float)."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def exif_gps(path: Path) -> list[str]:
    out = subprocess.run(
        ["exiftool", "-s", "-G", "-a", str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [line for line in out.splitlines() if "GPS" in line or "[EXIF]" in line]


REQUIRED_FIELDS = (
    "t_uploaded",
    "t_queued",
    "t_picked",
    "t_written",
    "t_done",
    "worker_arch",
    "worker_capacity",
    "worker_az",
    "worker_task",
    "end_to_end_ms",
    "processing_ms",
    "queue_wait_ms",
)


def item_failures(item: dict[str, Any], version_id: str) -> list[str]:
    """What is wrong with the ledger item of a finished smoke image (empty = PASS)."""
    failures: list[str] = []
    outputs = item.get("outputs", {})
    if item["status"] != "DONE":
        failures.append(f"status {item['status']} {item.get('reason_code')}")
    if sorted(outputs) != sorted(EXPECTED):
        failures.append(f"outputs {sorted(outputs)}")
    for field in REQUIRED_FIELDS:
        if field not in item:
            failures.append(f"missing {field}")
    if item.get("worker_arch") != "arm64":
        failures.append(f"worker_arch {item.get('worker_arch')}")
    if item.get("had_gps") is not True:
        failures.append("input not recorded as had_gps=true")
    if item.get("src_version_id") != version_id:
        failures.append("processed a different object version")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="dev")
    parser.add_argument("--timeout", type=int, default=420)
    parser.add_argument("--run-id", default="smoke")
    args = parser.parse_args()

    out = stack_outputs(args.env)
    originals, thumbs, table_name = (
        out["bucket_names"]["originals"],
        out["bucket_names"]["thumbnails"],
        out["table_name"],
    )
    s3 = boto3.client("s3")
    table = boto3.resource("dynamodb").Table(table_name)

    image_id = uuid7()
    key = f"uploads/{image_id}/original.jpg"
    body = jpeg_with_gps()
    t0 = time.time()
    put = s3.put_object(
        Bucket=originals, Key=key, Body=body, ContentType="image/jpeg", Metadata={"run-id": args.run_id}
    )
    log(f"uploaded s3://{originals}/{key} ({len(body)} bytes, version {put['VersionId']})")

    try:
        item = wait_for_terminal(table, image_id, args.timeout)
    except TimeoutError as exc:
        # Exit codes: 0 PASS, 1 FAIL (wrong result), 3 TIMEOUT (nothing terminal: scaling or worker stuck).
        timeout = {
            "result": "TIMEOUT",
            "failures": [str(exc)],
            "image_id": image_id,
            "timeout_s": args.timeout,
        }
        sys.stdout.write(json.dumps(timeout, indent=2) + "\n")
        return 3
    elapsed = round(time.time() - t0, 1)
    outputs = item.get("outputs", {})
    failures = item_failures(item, put["VersionId"])

    headers: dict[str, dict[str, str]] = {}
    for name, meta in outputs.items():
        head = s3.head_object(Bucket=thumbs, Key=meta["key"])
        headers[name] = {
            "ContentType": head["ContentType"],
            "CacheControl": head.get("CacheControl", ""),
            "bytes": str(head["ContentLength"]),
        }
        expected_type = "image/webp" if name.endswith(".webp") else "image/jpeg"
        if head["ContentType"] != expected_type or head.get("CacheControl") != CACHE_CONTROL:
            failures.append(f"headers {name}: {headers[name]}")

    gps_lines: list[str] = []
    if "md.jpg" in outputs:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "md.jpg"
            s3.download_file(thumbs, outputs["md.jpg"]["key"], str(path))
            gps_lines = exif_gps(path)
        if gps_lines:
            failures.append(f"metadata left in md.jpg: {gps_lines}")

    summary = {
        "result": "PASS" if not failures else "FAIL",
        "failures": failures,
        "image_id": image_id,
        "seconds_upload_to_done": elapsed,
        "item": {k: plain(v) for k, v in item.items() if k != "outputs"},
        "outputs": {
            k: {"key": v["key"], "bytes": int(v["bytes"]), "w": int(v["w"]), "h": int(v["h"])}
            for k, v in outputs.items()
        },
        "headers": headers,
        "exiftool_gps_or_exif_lines_in_md_jpg": gps_lines,
    }
    sys.stdout.write(json.dumps(summary, indent=2, default=str) + "\n")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
