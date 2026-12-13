"""Phase 2 failure paths on real AWS (task 2.12). Each subcommand prints JSON evidence.

bad-inputs            truncated JPEG, pixel bomb, text-as-jpg -> REJECTED with the right reason codes,
                      messages deleted, nothing in the DLQ
duplicate IMAGE_ID    replay an S3 event for a DONE image -> `duplicate` log, outputs' LastModified unchanged
chaos crash|hang      upload one object with x-amz-meta-chaos (needs CHAOS_HOOKS=on) and print its image_id
"""

from __future__ import annotations

import argparse
import io
import json
import struct
import sys
import time
import zlib
from datetime import UTC, datetime
from typing import Any

import boto3
from PIL import Image

from uc15 import TERMINAL, queue_depth, stack_outputs, uuid7

EXPECTED_REASONS = {
    "truncated_jpeg": "CORRUPT",
    "pixel_bomb_png": "TOO_MANY_PIXELS",
    "text_as_jpg": "UNSUPPORTED_FORMAT",
}


def log(message: str) -> None:
    sys.stderr.write(f"[failures {time.strftime('%H:%M:%S')}] {message}\n")


def truncated_jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (800, 600), (120, 30, 200)).save(buffer, "JPEG", quality=95)
    return buffer.getvalue()[: len(buffer.getvalue()) // 3]


def pixel_bomb_png(width: int = 20_000, height: int = 20_000) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\x00" * 64))
        + chunk(b"IEND", b"")
    )


def text_as_jpg() -> bytes:
    return b"this is not an image, just text renamed to .jpg\n" * 20


def ledger(out: dict[str, Any]) -> Any:
    """The images table, untyped: ledger items are free-form maps here."""
    return boto3.resource("dynamodb").Table(out["table_name"])


def wait_terminal(table: Any, ids: list[str], timeout_s: int = 600) -> dict[str, dict[str, Any]]:
    deadline, items = time.monotonic() + timeout_s, {}
    while time.monotonic() < deadline:
        for image_id in ids:
            item = table.get_item(Key={"image_id": image_id}, ConsistentRead=True).get("Item")
            if item:
                items[image_id] = item
        done = [i for i in ids if items.get(i, {}).get("status") in TERMINAL]
        log(f"{len(done)}/{len(ids)} terminal")
        if len(done) == len(ids):
            return items
        time.sleep(5)
    raise TimeoutError(f"not terminal after {timeout_s}s: {[i for i in ids if i not in items]}")


def wait_queue_empty(sqs: Any, url: str, timeout_s: int = 300) -> tuple[int, int]:
    deadline = time.monotonic() + timeout_s
    depth = queue_depth(sqs, url)
    while depth != (0, 0) and time.monotonic() < deadline:
        time.sleep(5)
        depth = queue_depth(sqs, url)
    return depth


def bad_inputs(out: dict[str, Any]) -> dict[str, Any]:
    s3, sqs = boto3.client("s3"), boto3.client("sqs")
    table = ledger(out)
    files = {
        "truncated_jpeg": ("jpg", truncated_jpeg()),
        "pixel_bomb_png": ("png", pixel_bomb_png()),
        "text_as_jpg": ("jpg", text_as_jpg()),
    }
    ids: dict[str, str] = {}
    for name, (ext, body) in files.items():
        ids[name] = uuid7()
        s3.put_object(
            Bucket=out["bucket_names"]["originals"],
            Key=f"uploads/{ids[name]}/original.{ext}",
            Body=body,
            Metadata={"run-id": "p2-bad-inputs"},
        )
        log(f"uploaded {name} as {ids[name]} ({len(body)} bytes)")
    items = wait_terminal(table, list(ids.values()))
    live_after = wait_queue_empty(sqs, out["queue_urls"]["live"])
    dlq_after = queue_depth(sqs, out["dlq_urls"]["live"])
    results = {
        name: {
            "image_id": ids[name],
            "status": items[ids[name]]["status"],
            "reason_code": items[ids[name]].get("reason_code"),
            "reason_detail": items[ids[name]].get("reason_detail"),
            "attempts": int(items[ids[name]].get("attempts", 0)),
            "expected": f"REJECTED/{EXPECTED_REASONS[name]}",
        }
        for name in files
    }
    ok = all(
        r["status"] == "REJECTED" and r["reason_code"] == EXPECTED_REASONS[n] for n, r in results.items()
    )
    ok = ok and live_after == (0, 0) and dlq_after == (0, 0)
    return {
        "result": "PASS" if ok else "FAIL",
        "inputs": results,
        "live_queue_after_visible_inflight": live_after,
        "live_dlq_after_visible_inflight": dlq_after,
    }


def duplicate(out: dict[str, Any], image_id: str) -> dict[str, Any]:
    s3, sqs, logs = boto3.client("s3"), boto3.client("sqs"), boto3.client("logs")
    table = ledger(out)
    item = table.get_item(Key={"image_id": image_id}, ConsistentRead=True)["Item"]
    if item["status"] != "DONE":
        raise SystemExit(f"{image_id} is {item['status']}, not DONE")
    thumbs = out["bucket_names"]["thumbnails"]

    def last_modified() -> dict[str, str]:
        return {
            name: s3.head_object(Bucket=thumbs, Key=o["key"])["LastModified"].isoformat()
            for name, o in sorted(item["outputs"].items())
        }

    before = last_modified()
    event = {
        "Records": [
            {
                "eventVersion": "2.1",
                "eventSource": "aws:s3",
                "awsRegion": boto3.session.Session().region_name,
                "eventTime": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                "eventName": "ObjectCreated:Put",
                "s3": {
                    "bucket": {"name": item["src_bucket"]},
                    "object": {
                        "key": item["src_key"],
                        "versionId": item.get("src_version_id"),
                        "size": int(item.get("src_bytes", 0)),
                    },
                },
            }
        ]
    }
    t_sent = int(time.time() * 1000)
    sent = sqs.send_message(QueueUrl=out["queue_urls"]["live"], MessageBody=json.dumps(event))
    log(f"replayed S3 event for {image_id} as message {sent['MessageId']}")
    depth = wait_queue_empty(sqs, out["queue_urls"]["live"], timeout_s=480)
    events: list[dict[str, Any]] = []
    for _ in range(24):  # log delivery lags a few seconds behind processing
        found = logs.filter_log_events(
            logGroupName=out["worker_services"]["live"]["log_group_name"],
            startTime=t_sent - 1000,
            filterPattern=f'{{ $.event = "duplicate" && $.image_id = "{image_id}" }}',
        )["events"]
        events = [json.loads(e["message"]) for e in found]
        if events:
            break
        time.sleep(5)
    after = last_modified()
    after_item = table.get_item(Key={"image_id": image_id}, ConsistentRead=True)["Item"]
    ok = bool(events) and before == after and after_item["status"] == "DONE" and depth == (0, 0)
    return {
        "result": "PASS" if ok else "FAIL",
        "image_id": image_id,
        "replayed_message_id": sent["MessageId"],
        "duplicate_log_events": events,
        "outputs_last_modified_before": before,
        "outputs_last_modified_after": after,
        "unchanged": before == after,
        "ledger_status_after": after_item["status"],
        "attempts_after": int(after_item.get("attempts", 0)),
        "live_queue_after_visible_inflight": depth,
    }


def chaos(out: dict[str, Any], mode: str) -> dict[str, Any]:
    from uc15 import jpeg_with_gps

    image_id = uuid7()
    key = f"uploads/{image_id}/original.jpg"
    boto3.client("s3").put_object(
        Bucket=out["bucket_names"]["originals"],
        Key=key,
        Body=jpeg_with_gps(seed=7),
        ContentType="image/jpeg",
        Metadata={"chaos": mode, "run-id": f"p2-chaos-{mode}"},
    )
    return {
        "image_id": image_id,
        "key": key,
        "chaos": mode,
        "uploaded_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--env", default="dev")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("bad-inputs")
    dup = sub.add_parser("duplicate")
    dup.add_argument("image_id")
    ch = sub.add_parser("chaos")
    ch.add_argument("mode", choices=["crash", "hang"])
    args = parser.parse_args()

    out = stack_outputs(args.env)
    if args.cmd == "bad-inputs":
        result = bad_inputs(out)
    elif args.cmd == "duplicate":
        result = duplicate(out, args.image_id)
    else:
        result = chaos(out, args.mode)
    sys.stdout.write(json.dumps(result, indent=2, default=str) + "\n")
    return 0 if result.get("result", "PASS") == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
