"""Summarise a chaos run (crash -> DLQ -> redrive, or hang -> auto-heal) into evidence JSON.

python tools/chaos_evidence.py dlq IMAGE_ID      attempts, DLQ alarm history, SNS deliveries, final status
python tools/chaos_evidence.py heal IMAGE_ID     unhealthy task replaced by ECS, image DONE on a later attempt
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3

from uc15 import stack_outputs


def plain(value: Any) -> Any:
    return int(value) if hasattr(value, "to_integral_value") else value


def logs_for(out: dict[str, Any], pattern: str, hours: int = 3) -> list[dict[str, Any]]:
    logs = boto3.client("logs")
    start = int((datetime.now(UTC) - timedelta(hours=hours)).timestamp() * 1000)
    events: list[dict[str, Any]] = []
    for page in logs.get_paginator("filter_log_events").paginate(
        logGroupName=out["worker_services"]["live"]["log_group_name"], startTime=start, filterPattern=pattern
    ):
        events += [
            {"stream": e["logStreamName"].rsplit("/", 1)[1], **json.loads(e["message"])}
            for e in page["events"]
        ]
    return events


def dlq(out: dict[str, Any], image_id: str) -> dict[str, Any]:
    cw = boto3.client("cloudwatch")
    item = boto3.resource("dynamodb").Table(out["table_name"]).get_item(Key={"image_id": image_id})["Item"]
    claims = [
        e for e in logs_for(out, f'{{ $.image_id = "{image_id}" }}') if e["event"] in {"claimed", "done"}
    ]
    history = cw.describe_alarm_history(
        AlarmName=f"{out['name_prefix']}-live-dlq-not-empty", HistoryItemType="StateUpdate", MaxRecords=6
    )["AlarmHistoryItems"]
    sns = cw.get_metric_statistics(
        Namespace="AWS/SNS",
        MetricName="NumberOfNotificationsDelivered",
        Dimensions=[{"Name": "TopicName", "Value": out["alerts_topic_arn"].rsplit(":", 1)[1]}],
        StartTime=datetime.now(UTC) - timedelta(hours=3),
        EndTime=datetime.now(UTC),
        Period=10800,
        Statistics=["Sum"],
    )["Datapoints"]
    delivered = int(sns[0]["Sum"]) if sns else 0
    to_alarm = [h for h in history if "to ALARM" in h["HistorySummary"]]
    alarm_at = to_alarm[0]["Timestamp"].isoformat() if to_alarm else "-"
    crash_claims = [c for c in claims if c["event"] == "claimed"][:3]
    ok = len(crash_claims) == 3 and bool(to_alarm) and item["status"] == "DONE" and delivered > 0
    return {
        "result": "PASS" if ok else "FAIL",
        "summary": f"3 receives crashed (attempts 1-3) -> DLQ -> alarm ALARM at {alarm_at}, SNS delivered "
        f"{delivered}; redrive with hooks off -> {item['status']!s} on attempt {plain(item.get('attempts'))}",
        "image_id": image_id,
        "claims_and_done": claims,
        "dlq_alarm_history": [
            {"at": h["Timestamp"].isoformat(), "summary": h["HistorySummary"]} for h in history
        ],
        "sns_notifications_delivered_3h": delivered,
        "ledger_final": {
            k: plain(v) for k, v in item.items() if k in {"status", "attempts", "last_error", "t_done"}
        },
    }


def heal(out: dict[str, Any], image_id: str) -> dict[str, Any]:
    ecs = boto3.client("ecs")
    item = boto3.resource("dynamodb").Table(out["table_name"]).get_item(Key={"image_id": image_id})["Item"]
    claims = [
        e
        for e in logs_for(out, f'{{ $.image_id = "{image_id}" }}')
        if e["event"] in {"claimed", "done", "chaos_hang"}
    ]
    message_ids = {c["message_id"] for c in claims if c["event"] == "claimed"}
    for mid in message_ids:  # the chaos_hang line carries the message id, not the image id
        claims += [e for e in logs_for(out, f'{{ $.message_id = "{mid}" && $.event = "chaos_hang" }}')]
    claims.sort(key=lambda e: e["ts"])
    hung_task = next((c["stream"] for c in claims if c["event"] == "chaos_hang"), None)
    task = ecs.describe_tasks(cluster=out["cluster_name"], tasks=[hung_task])["tasks"][0] if hung_task else {}
    events = ecs.describe_services(
        cluster=out["cluster_name"], services=[out["worker_services"]["live"]["service_name"]]
    )["services"][0]["events"]
    related = [
        {"at": e["createdAt"].isoformat(), "message": e["message"]}
        for e in events
        if (hung_task and hung_task in e["message"]) or "unhealthy" in e["message"]
    ]
    done_task = next((c["stream"] for c in claims if c["event"] == "done"), None)
    ok = (
        bool(hung_task)
        and task.get("healthStatus") == "UNHEALTHY"
        and item["status"] == "DONE"
        and done_task not in (None, hung_task)
    )
    return {
        "result": "PASS" if ok else "FAIL",
        "summary": f"hung task {str(hung_task)[:8]} -> health {task.get('healthStatus')} -> stopped "
        f"({task.get('stoppedReason')}); image DONE on attempt {plain(item.get('attempts'))} "
        f"by task {str(done_task)[:8]}",
        "image_id": image_id,
        "log_events": claims,
        "hung_task": {
            k: str(task.get(k))
            for k in (
                "taskArn",
                "healthStatus",
                "lastStatus",
                "stopCode",
                "stoppedReason",
                "startedAt",
                "stoppingAt",
                "stoppedAt",
            )
        },
        "service_events": sorted(related, key=lambda e: e["at"]),
        "ledger_final": {
            k: plain(v) for k, v in item.items() if k in {"status", "attempts", "worker_task", "t_done"}
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("kind", choices=["dlq", "heal"])
    parser.add_argument("image_id")
    parser.add_argument("--env", default="dev")
    args = parser.parse_args()
    out = stack_outputs(args.env)
    result = dlq(out, args.image_id) if args.kind == "dlq" else heal(out, args.image_id)
    sys.stdout.write(json.dumps(result, indent=2, default=str) + "\n")
    return 0 if result["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
