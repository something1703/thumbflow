"""Rollback rehearsal (Phase 3.8, small E7): a fail-all revision is rolled back by ECS, and no image is lost.

1. A steady trickle of uploads (default 1/s) keeps traffic and running tasks on the live lane.
2. deploy-worker is dispatched with fault_mode=fail_all: CI builds a `-failall` image whose jobs all fail
   retryably and deploys it with --expect-rollback.
3. The lane's worker-error-rate alarm goes to ALARM; ECS rolls back to the previous revision by itself.
4. The trickle stops, the alarm returns to OK, the DLQ (images that failed 3 times in the bad window) is
   redriven, and every uploaded image must reach DONE.

Evidence in docs/evidence/phase-3/: 06-rollback.json, -service-events.txt, -alarm-history.json.
Usage: python tools/rollback_rehearsal.py [--env dev] [--rate 1] [--warmup 240]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3

from uc15 import TERMINAL, jpeg_with_gps, queue_depth, run_counts, stack_outputs, uuid7

EVIDENCE = Path(__file__).resolve().parent.parent / "docs" / "evidence" / "phase-3"


def log(message: str) -> None:
    sys.stderr.write(f"[rehearsal {time.strftime('%H:%M:%S')}] {message}\n")


def gh(*args: str, attempts: int = 8) -> str:
    """Run gh, retrying transient network failures (TLS/DNS blips)."""
    for attempt in range(1, attempts + 1):
        done = subprocess.run(["gh", *args], check=False, capture_output=True, text=True)
        if done.returncode == 0:
            return done.stdout.strip()
        if attempt == attempts:
            raise RuntimeError(f"gh {' '.join(args)} failed: {done.stderr.strip()}")
        time.sleep(5 * attempt)
    raise AssertionError("unreachable")


class Trickle(threading.Thread):
    """Uploads one image every 1/rate seconds until stopped (or `limit` uploads)."""

    def __init__(self, bucket: str, run_id: str, rate: float, limit: int) -> None:
        super().__init__(daemon=True)
        self.bucket, self.run_id, self.rate, self.limit = bucket, run_id, rate, limit
        self.stop = threading.Event()
        self.sent: list[str] = []

    def run(self) -> None:
        s3, bodies, t0 = boto3.client("s3"), [jpeg_with_gps(seed=i) for i in range(4)], time.time()
        for i in range(self.limit):
            if self.stop.is_set():
                return
            image_id = uuid7()
            s3.put_object(
                Bucket=self.bucket,
                Key=f"uploads/{image_id}/original.jpg",
                Body=bodies[i % len(bodies)],
                ContentType="image/jpeg",
                Metadata={"run-id": self.run_id},
            )
            self.sent.append(image_id)
            self.stop.wait(max(0.0, t0 + (i + 1) / self.rate - time.time()))


def latest_dispatch() -> str:
    return gh(
        "run", "list", "--workflow", "deploy-worker.yml", "--event", "workflow_dispatch",
        "--limit", "1", "--json", "databaseId", "-q", ".[0].databaseId",
    )  # fmt: skip


def dispatch(env: str) -> int:
    before = latest_dispatch()
    gh("workflow", "run", "deploy-worker.yml", "-f", f"env={env}", "-f", "fault_mode=fail_all")
    while (latest := latest_dispatch()) in ("", before):
        time.sleep(5)
    return int(latest)


def wait_run(run: int) -> str:
    """Poll the workflow run until it completes (tolerates network blips), return its conclusion."""
    while gh("run", "view", str(run), "--json", "status", "-q", ".status") != "completed":
        time.sleep(20)
    return gh("run", "view", str(run), "--json", "conclusion", "-q", ".conclusion")


def wait_alarm(cw: Any, name: str, state: str, timeout_s: int) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if cw.describe_alarms(AlarmNames=[name])["MetricAlarms"][0]["StateValue"] == state:
            return True
        time.sleep(15)
    return False


def redrive_and_wait(
    sqs: Any, table: Any, dlq_url: str, run_id: str, expected: int
) -> tuple[int, dict[str, int]]:
    """Move any DLQ messages back to the live queue, then wait until the run's images are terminal."""
    in_dlq = queue_depth(sqs, dlq_url)[0]
    if in_dlq:
        dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"][
            "QueueArn"
        ]
        sqs.start_message_move_task(SourceArn=dlq_arn)
        log(f"redriving {in_dlq} DLQ messages to the live queue")
    deadline, counts = time.monotonic() + 1200, {}
    while time.monotonic() < deadline:
        counts = run_counts(table, run_id)
        terminal = sum(v for k, v in counts.items() if k in TERMINAL)
        if terminal >= expected and not queue_depth(sqs, dlq_url)[0]:
            break
        time.sleep(15)
    return in_dlq, counts


def write_ecs_and_alarm_evidence(cw: Any, service: dict[str, Any], alarm: str, since: datetime) -> list[str]:
    events = service["events"]
    events = sorted((e for e in events if e["createdAt"] >= since), key=lambda e: e["createdAt"])
    lines = [f"{e['createdAt'].isoformat()}  {e['message']}" for e in events]
    (EVIDENCE / "06-rollback-service-events.txt").write_text("\n".join(lines) + "\n")
    history = cw.describe_alarm_history(AlarmName=alarm, HistoryItemType="StateUpdate", StartDate=since)
    items = [
        {"at": h["Timestamp"].isoformat(), "summary": h["HistorySummary"]}
        for h in history["AlarmHistoryItems"]
    ]
    (EVIDENCE / "06-rollback-alarm-history.json").write_text(json.dumps(items, indent=2) + "\n")
    return [e["message"] for e in events if "roll" in e["message"].lower() or "alarm" in e["message"].lower()]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="dev")
    parser.add_argument("--rate", type=float, default=1.0)
    parser.add_argument("--max-uploads", type=int, default=1500)
    parser.add_argument("--warmup", type=int, default=240, help="seconds of trickle before the bad deploy")
    args = parser.parse_args()

    out = stack_outputs(args.env)
    cluster, lane = out["cluster_name"], out["worker_services"]["live"]
    service, alarm = lane["service_name"], lane["error_rate_alarm"]
    ecs, cw, sqs = boto3.client("ecs"), boto3.client("cloudwatch"), boto3.client("sqs")

    def describe() -> dict[str, Any]:
        svc: dict[str, Any] = dict(ecs.describe_services(cluster=cluster, services=[service])["services"][0])
        return svc

    before_td, started = describe()["taskDefinition"], datetime.now(UTC)
    run_id = f"p3-rollback-{int(time.time())}"

    trickle = Trickle(out["bucket_names"]["originals"], run_id, args.rate, args.max_uploads)
    trickle.start()
    log(f"trickle {args.rate}/s (run_id={run_id}); {args.warmup}s warm-up so tasks are running")
    time.sleep(args.warmup)
    run = dispatch(args.env)
    log(f"dispatched deploy-worker fault_mode=fail_all: run {run}")
    tripped = wait_alarm(cw, alarm, "ALARM", 1500)
    log(f"{alarm}: {'ALARM' if tripped else 'never tripped'}")
    conclusion = wait_run(run)
    log(f"deploy-worker run {run}: {conclusion}")
    trickle.stop.set()
    trickle.join()
    after_td = describe()["taskDefinition"]
    back_to_ok = wait_alarm(cw, alarm, "OK", 900)
    log(f"trickle stopped after {len(trickle.sent)} uploads; {alarm} OK again: {back_to_ok}")

    table = boto3.resource("dynamodb").Table(out["table_name"])
    in_dlq, counts = redrive_and_wait(sqs, table, out["dlq_urls"]["live"], run_id, len(trickle.sent))
    rollback_events = write_ecs_and_alarm_evidence(cw, describe(), alarm, started)
    done = counts.get("DONE", 0)
    summary: dict[str, Any] = {
        "run_id": run_id,
        "started_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "workflow_run": run,
        "task_definition_before": before_td.rsplit("/", 1)[1],
        "task_definition_after": after_td.rsplit("/", 1)[1],
        "alarm": alarm,
        "alarm_tripped": tripped,
        "alarm_back_to_ok": back_to_ok,
        "rolled_back": conclusion == "success" and after_td == before_td,
        "rollback_events": rollback_events,
        "uploaded": len(trickle.sent),
        "dlq_redriven": in_dlq,
        "ledger": counts,
        "lost_images": len(trickle.sent) - done,
    }
    summary["summary"] = (
        f"fail_all revision rolled back to {summary['task_definition_after']} by {alarm}, no human action; "
        f"{done}/{len(trickle.sent)} trickle images DONE ({in_dlq} via DLQ redrive)"
    )
    (EVIDENCE / "06-rollback.json").write_text(json.dumps(summary, indent=2, default=str) + "\n")
    sys.stdout.write(json.dumps(summary, indent=2, default=str) + "\n")
    return 0 if summary["rolled_back"] and tripped and summary["lost_images"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
