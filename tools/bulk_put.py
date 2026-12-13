"""Concurrent direct-S3 uploader for Phase 2 scaling runs (the real loadgen arrives in Phase 5).

Every object is tagged with x-amz-meta-run-id so the worker records run_id and `by_run` counts the batch.
Usage: python tools/bulk_put.py --env dev --count 1000 --run-id p2-scale-1 [--threads 32] [--wait 1800]
Prints a JSON summary; with --wait, polls the ledger until every image of the run is terminal.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import boto3
from botocore.config import Config

from uc15 import TERMINAL, jpeg_with_gps, queue_depth, run_counts, stack_outputs, uuid7


def log(message: str) -> None:
    sys.stderr.write(f"[bulk_put {time.strftime('%H:%M:%S')}] {message}\n")


def wait_for_run(out: dict[str, Any], *, run_id: str, count: int, timeout_s: int) -> dict[str, int]:
    table, sqs, queue_url = (
        boto3.resource("dynamodb").Table(out["table_name"]),
        boto3.client("sqs"),
        out["queue_urls"]["live"],
    )
    deadline, counts = time.monotonic() + timeout_s, {}
    while time.monotonic() < deadline:
        counts = run_counts(table, run_id)
        visible, in_flight = queue_depth(sqs, queue_url)
        log(f"ledger {counts} | queue visible={visible} in_flight={in_flight}")
        if sum(v for k, v in counts.items() if k in TERMINAL) >= count:
            return counts
        time.sleep(15)
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="dev")
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--run-id", required=True, help="3-40 chars of [a-z0-9-]")
    parser.add_argument("--threads", type=int, default=32)
    parser.add_argument("--variants", type=int, default=8, help="distinct generated images (bytes differ)")
    parser.add_argument("--wait", type=int, default=0, help="seconds to wait for every image to be terminal")
    parser.add_argument("--rate", type=float, default=0, help="uploads per second; 0 = as fast as possible")
    args = parser.parse_args()

    out = stack_outputs(args.env)
    bucket = out["bucket_names"]["originals"]
    s3 = boto3.client("s3", config=Config(max_pool_connections=args.threads, retries={"mode": "standard"}))
    bodies = [jpeg_with_gps(seed=i) for i in range(args.variants)]

    def put(i: int) -> str:
        image_id = uuid7()
        s3.put_object(
            Bucket=bucket,
            Key=f"uploads/{image_id}/original.jpg",
            Body=bodies[i % len(bodies)],
            ContentType="image/jpeg",
            Metadata={"run-id": args.run_id},
        )
        return image_id

    t0 = time.time()
    if args.rate > 0:  # steady trickle, e.g. 1/s during the rollback rehearsal
        ids = []
        for i in range(args.count):
            ids.append(put(i))
            time.sleep(max(0.0, t0 + (i + 1) / args.rate - time.time()))
    else:
        with ThreadPoolExecutor(max_workers=args.threads) as pool:
            ids = list(pool.map(put, range(args.count)))
    upload_s = round(time.time() - t0, 1)
    log(f"uploaded {len(ids)} objects in {upload_s}s (run_id={args.run_id})")

    summary: dict[str, Any] = {
        "run_id": args.run_id,
        "uploaded": len(ids),
        "upload_seconds": upload_s,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0)),
    }
    if args.wait:
        counts = wait_for_run(out, run_id=args.run_id, count=len(ids), timeout_s=args.wait)
        summary |= {"ledger": counts, "all_terminal_after_s": round(time.time() - t0, 1)}
    sys.stdout.write(json.dumps(summary, indent=2) + "\n")
    return 0 if not args.wait or summary["ledger"].get("DONE", 0) == len(ids) else 1


if __name__ == "__main__":
    sys.exit(main())
