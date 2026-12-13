"""Export CloudWatch graphs as PNG evidence (aws cloudwatch get-metric-widget-image).

Usage: python tools/widgets.py --start 2026-12-13T16:00:00Z --end 2026-12-13T16:40:00Z --out DIR [--lane live]
Writes queue-vs-tasks.png (visible + in flight vs desired/running tasks, scaling alarms as annotations),
throughput.png (Processed per minute by outcome) and latency.png (EndToEndMs / ProcessingMs p50, p95).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import boto3

from uc15 import stack_outputs

NS = "UC15/Pipeline"


def queue_vs_tasks(region: str, cluster: str, service: str, queue: str, alarms: list[str]) -> dict[str, Any]:
    return {
        "title": f"{queue}: backlog vs tasks (step scaling on ApproximateNumberOfMessagesVisible)",
        "region": region,
        "width": 1200,
        "height": 500,
        "period": 60,
        "stat": "Maximum",
        "metrics": [
            [
                "AWS/SQS",
                "ApproximateNumberOfMessagesVisible",
                "QueueName",
                queue,
                {"label": "visible", "color": "#e8590c"},
            ],
            [
                "AWS/SQS",
                "ApproximateNumberOfMessagesNotVisible",
                "QueueName",
                queue,
                {"label": "in flight", "color": "#f08c00"},
            ],
            [
                "ECS/ContainerInsights",
                "DesiredTaskCount",
                "ServiceName",
                service,
                "ClusterName",
                cluster,
                {"label": "desired tasks", "yAxis": "right", "color": "#1c7ed6"},
            ],
            [
                "ECS/ContainerInsights",
                "RunningTaskCount",
                "ServiceName",
                service,
                "ClusterName",
                cluster,
                {"label": "running tasks", "yAxis": "right", "color": "#2f9e44"},
            ],
        ],
        "yAxis": {"left": {"label": "messages", "min": 0}, "right": {"label": "tasks", "min": 0}},
        # get-metric-widget-image rejects alarm annotations; mark the scale-out threshold instead.
        "annotations": {
            "horizontal": [
                {"value": 0, "label": f"scale-out when visible > 0 ({', '.join(alarms) or 'alarm'})"}
            ]
        },
    }


def throughput(region: str, lane: str) -> dict[str, Any]:
    outcomes = ["Done", "Rejected", "Duplicate", "Retry", "Error"]
    return {
        "title": f"{lane}: images per minute by outcome (EMF {NS}/Processed)",
        "region": region,
        "width": 1200,
        "height": 400,
        "period": 60,
        "stat": "Sum",
        "metrics": [[NS, "Processed", "Lane", lane, "Outcome", o, {"label": o}] for o in outcomes],
        "yAxis": {"left": {"min": 0}},
    }


def latency(region: str, lane: str) -> dict[str, Any]:
    return {
        "title": f"{lane}: end-to-end and processing latency (ms)",
        "region": region,
        "width": 1200,
        "height": 400,
        "period": 60,
        "metrics": [
            [NS, "EndToEndMs", "Lane", lane, "Outcome", "Done", {"stat": "p50", "label": "end-to-end p50"}],
            [NS, "EndToEndMs", "Lane", lane, "Outcome", "Done", {"stat": "p95", "label": "end-to-end p95"}],
            [NS, "ProcessingMs", "Lane", lane, "Outcome", "Done", {"stat": "p50", "label": "processing p50"}],
            [NS, "ProcessingMs", "Lane", lane, "Outcome", "Done", {"stat": "p95", "label": "processing p95"}],
        ],
        "yAxis": {"left": {"min": 0}},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="dev")
    parser.add_argument("--lane", default="live", choices=["live", "backfill"])
    parser.add_argument("--start", required=True, help="ISO 8601, e.g. 2026-12-13T16:00:00Z")
    parser.add_argument("--end", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    out = stack_outputs(args.env)
    cw = boto3.client("cloudwatch")
    region = cw.meta.region_name
    service = out["worker_services"][args.lane]
    alarm_names = [service["scaling_alarm_names"]["out"], service["scaling_alarm_names"]["in"]]
    alarm_arns = [a["AlarmName"] for a in cw.describe_alarms(AlarmNames=alarm_names)["MetricAlarms"]][:1]
    queue = out["queue_urls"][args.lane].rsplit("/", 1)[1]
    widgets = {
        "queue-vs-tasks": queue_vs_tasks(
            region, out["cluster_name"], service["service_name"], queue, alarm_arns
        ),
        "throughput": throughput(region, args.lane),
        "latency": latency(region, args.lane),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    for name, base in widgets.items():
        widget = base | {"start": args.start, "end": args.end, "timezone": "+0530"}
        png = cw.get_metric_widget_image(MetricWidget=json.dumps(widget), OutputFormat="png")[
            "MetricWidgetImage"
        ]
        (args.out / f"{name}.png").write_bytes(png)
        (args.out / f"{name}.widget.json").write_text(json.dumps(widget, indent=2) + "\n")
        sys.stderr.write(f"wrote {args.out / name}.png ({len(png)} bytes)\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
