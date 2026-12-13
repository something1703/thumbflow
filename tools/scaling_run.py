"""Phase 2 scaling run (task 2.13): from 0 tasks, upload N images, sample the service, wait until back at 0.

Writes JSON evidence: peak desired, AZs and capacity seen, time to drain, time back to 0, ledger.
Usage: python tools/scaling_run.py --env dev --count 1000 --run-id p2-scale-1
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3

from uc15 import queue_depth, run_counts, stack_outputs

HERE = Path(__file__).resolve().parent


def log(message: str) -> None:
    sys.stderr.write(f"[scaling_run {time.strftime('%H:%M:%S')}] {message}\n")


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def sample(ecs: Any, cluster: str, service: str) -> dict[str, Any]:
    svc = ecs.describe_services(cluster=cluster, services=[service])["services"][0]
    arns = ecs.list_tasks(cluster=cluster, serviceName=service, desiredStatus="RUNNING")["taskArns"]
    tasks = []
    for i in range(0, len(arns), 100):
        tasks += ecs.describe_tasks(cluster=cluster, tasks=arns[i : i + 100])["tasks"]
    return {
        "desired": svc["desiredCount"],
        "running": svc["runningCount"],
        "pending": svc["pendingCount"],
        "tasks": [
            (
                t["taskArn"].rsplit("/", 1)[1][:8],
                t.get("availabilityZone"),
                t.get("capacityProviderName"),
                t.get("lastStatus"),
            )
            for t in tasks
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="dev")
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--timeout", type=int, default=3600)
    args = parser.parse_args()

    out = stack_outputs(args.env)
    ecs, sqs = boto3.client("ecs"), boto3.client("sqs")
    table = boto3.resource("dynamodb").Table(out["table_name"])
    cluster, service, queue = (
        out["cluster_name"],
        out["worker_services"]["live"]["service_name"],
        out["queue_urls"]["live"],
    )

    while (
        (s := sample(ecs, cluster, service))["desired"] or s["running"] or queue_depth(sqs, queue) != (0, 0)
    ):
        log(
            f"waiting for idle: desired={s['desired']} running={s['running']} queue={queue_depth(sqs, queue)}"
        )
        time.sleep(20)
    start = now_iso()
    t0 = time.monotonic()
    log(f"idle; uploading {args.count} at {start}")
    subprocess.run(
        [
            sys.executable,
            str(HERE / "bulk_put.py"),
            "--env",
            args.env,
            "--count",
            str(args.count),
            "--run-id",
            args.run_id,
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )

    timeline: list[dict[str, Any]] = []
    azs: set[str] = set()
    capacity: dict[str, int] = {}
    seen: set[str] = set()
    all_done_s = drained_s = zero_s = None
    while time.monotonic() - t0 < args.timeout:
        s = sample(ecs, cluster, service)
        visible, in_flight = queue_depth(sqs, queue)
        counts = run_counts(table, args.run_id)
        elapsed = round(time.monotonic() - t0)
        for task_id, az, cap, _ in s["tasks"]:
            azs.add(str(az))
            if task_id not in seen:
                seen.add(task_id)
                capacity[str(cap)] = capacity.get(str(cap), 0) + 1
        timeline.append(
            {
                "t_s": elapsed,
                "desired": s["desired"],
                "running": s["running"],
                "pending": s["pending"],
                "visible": visible,
                "in_flight": in_flight,
                "done": counts.get("DONE", 0),
            }
        )
        log(
            f"+{elapsed}s desired={s['desired']} running={s['running']} visible={visible} "
            f"in_flight={in_flight} "
            f"done={counts.get('DONE', 0)} azs={sorted(azs)}"
        )
        if all_done_s is None and counts.get("DONE", 0) >= args.count:
            all_done_s = elapsed
        if all_done_s is not None and drained_s is None and (visible, in_flight) == (0, 0):
            drained_s = elapsed
        if drained_s is not None and s["desired"] == 0 and s["running"] == 0:
            zero_s = elapsed
            break
        time.sleep(15)
    end = now_iso()
    counts = run_counts(table, args.run_id)
    peak = max(p["desired"] for p in timeline)
    to_zero = None if zero_s is None or drained_s is None else zero_s - drained_s
    ok = (
        counts.get("DONE", 0) == args.count
        and peak >= 3
        and zero_s is not None
        and drained_s is not None
        and zero_s - drained_s <= 420
        and len(azs) >= 2
    )
    result = {
        "result": "PASS" if ok else "FAIL",
        "summary": f"{counts.get('DONE', 0)}/{args.count} DONE in {all_done_s}s; desired peaked at {peak}; "
        f"queue empty at +{drained_s}s, desired back to 0 at +{zero_s}s ({to_zero}s after empty); "
        f"tasks in {len(azs)} AZs; capacity {capacity}",
        "run_id": args.run_id,
        "start": start,
        "end": end,
        "peak_desired": peak,
        "tasks_seen": len(seen),
        "azs": sorted(azs),
        "capacity_providers": capacity,
        "all_done_s": all_done_s,
        "queue_empty_s": drained_s,
        "back_to_zero_s": zero_s,
        "ledger": counts,
        "timeline": timeline,
    }
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
