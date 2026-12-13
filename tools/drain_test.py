"""Phase 2 graceful-stop test (task 2.12): stop a busy worker task mid-batch; nothing may be lost.

Uploads N images (run_id tagged), waits until a live task is processing, calls ecs stop-task on it, then waits
for the whole run to be DONE and collects that task's drain_started / drain_completed logs.
Usage: python tools/drain_test.py --env dev --count 200 --run-id p2-drain-1
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import boto3

from uc15 import TERMINAL, queue_depth, run_counts, stack_outputs

HERE = Path(__file__).resolve().parent
DRAIN_EVENTS = '{ $.event = "stop_requested" || $.event = "drain_started" || $.event = "drain_completed" }'


def log(message: str) -> None:
    sys.stderr.write(f"[drain_test {time.strftime('%H:%M:%S')}] {message}\n")


def busy_task(logs: Any, group: str, since_ms: int) -> str | None:
    """A task id that has logged a claim since `since_ms` (it is processing right now)."""
    found = logs.filter_log_events(
        logGroupName=group, startTime=since_ms, filterPattern='{ $.event = "claimed" }', limit=50
    )["events"]
    return found[-1]["logStreamName"].rsplit("/", 1)[1] if found else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="dev")
    parser.add_argument("--count", type=int, default=200)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--timeout", type=int, default=1500)
    args = parser.parse_args()

    out = stack_outputs(args.env)
    ecs, logs, sqs = boto3.client("ecs"), boto3.client("logs"), boto3.client("sqs")
    table = boto3.resource("dynamodb").Table(out["table_name"])
    cluster, group = out["cluster_name"], out["worker_services"]["live"]["log_group_name"]
    t0_ms = int(time.time() * 1000)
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

    deadline, task_id = time.monotonic() + 900, None
    while task_id is None and time.monotonic() < deadline:
        counts = run_counts(table, args.run_id)
        if counts.get("DONE", 0) >= 10:  # several tasks are up and busy, mid-batch
            task_id = busy_task(logs, group, t0_ms)
        else:
            log(f"waiting for processing to start: {counts}")
            time.sleep(10)
    if task_id is None:
        raise SystemExit("no busy task found")
    before = run_counts(table, args.run_id)
    stopped_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    ecs.stop_task(cluster=cluster, task=task_id, reason="Phase 2 graceful-stop test")
    log(f"stop-task {task_id} at {stopped_at} with ledger {before}")

    deadline, counts = time.monotonic() + args.timeout, {}
    while time.monotonic() < deadline:
        counts = run_counts(table, args.run_id)
        log(f"ledger {counts} queue {queue_depth(sqs, out['queue_urls']['live'])}")
        if sum(v for k, v in counts.items() if k in TERMINAL) >= args.count:
            break
        time.sleep(15)

    drain: list[dict[str, Any]] = []
    for _ in range(12):
        events = logs.filter_log_events(
            logGroupName=group,
            logStreamNames=[f"worker/worker/{task_id}"],
            startTime=t0_ms,
            filterPattern=DRAIN_EVENTS,
        )["events"]
        drain = [json.loads(e["message"]) for e in events]
        if any(d["event"] == "drain_completed" for d in drain):
            break
        time.sleep(5)
    task = ecs.describe_tasks(cluster=cluster, tasks=[task_id])["tasks"][0]
    completed = next((d for d in drain if d["event"] == "drain_completed"), {})
    ok = counts.get("DONE", 0) == args.count and bool(completed) and completed.get("abandoned", 1) == 0
    summary = (
        f"stop-task on busy task {task_id[:8]}: "
        f"drain in_flight_completed={completed.get('in_flight_completed')} "
        f"released={completed.get('released')} abandoned={completed.get('abandoned')} in "
        f"{completed.get('seconds')} s; {counts.get('DONE', 0)}/{args.count} DONE"
    )
    result = {
        "result": "PASS" if ok else "FAIL",
        "summary": summary,
        "run_id": args.run_id,
        "task_id": task_id,
        "stopped_at": stopped_at,
        "ledger_at_stop": before,
        "ledger_final": counts,
        "drain_logs": drain,
        "task_stop": {k: str(task.get(k)) for k in ("stopCode", "stoppedReason", "stoppingAt", "stoppedAt")},
        "container_exit_code": task["containers"][0].get("exitCode"),
    }
    sys.stdout.write(json.dumps(result, indent=2, default=str) + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
