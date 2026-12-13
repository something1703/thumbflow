"""`make status` (v2): queue depths, DLQs, worker services and every project alarm.

Read-only. Per worker service: ECS desired/running/pending, rollout state, scalable-target bounds,
scaling mode (from the attached policy types) and the latest Application Auto Scaling activity.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

import boto3

if TYPE_CHECKING:
    from mypy_boto3_application_autoscaling import ApplicationAutoScalingClient
    from mypy_boto3_cloudwatch import CloudWatchClient
    from mypy_boto3_ecs import ECSClient
    from mypy_boto3_sqs import SQSClient
    from mypy_boto3_sqs.literals import QueueAttributeNameType

QUEUE_ATTRS: tuple[QueueAttributeNameType, ...] = (
    "ApproximateNumberOfMessages",
    "ApproximateNumberOfMessagesNotVisible",
    "ApproximateNumberOfMessagesDelayed",
)
LANES = ("live", "live-dlq", "backfill", "backfill-dlq")
WORKER_LANES = ("live", "backfill")


@dataclass(frozen=True)
class QueueRow:
    name: str
    visible: int
    in_flight: int
    delayed: int


@dataclass(frozen=True)
class AlarmRow:
    name: str
    state: str
    updated: str


@dataclass(frozen=True)
class ServiceRow:
    name: str
    desired: int
    running: int
    pending: int
    rollout: str
    bounds: str
    mode: str
    last_activity: str


def scaling_mode(policy_types: set[str]) -> str:
    """step_visible uses step policies on queue alarms; backlog_per_task uses target tracking (Phase 4)."""
    if not policy_types:
        return "none"
    if policy_types == {"StepScaling"}:
        return "step_visible"
    if "TargetTrackingScaling" in policy_types:
        return "backlog_per_task"
    return "/".join(sorted(policy_types))


def last_activity(aas: ApplicationAutoScalingClient, resource: str) -> str:
    activities = aas.describe_scaling_activities(ServiceNamespace="ecs", ResourceId=resource, MaxResults=1)[
        "ScalingActivities"
    ]
    if not activities:
        return "-"
    a = activities[0]
    return f"{a['StartTime'].strftime('%H:%M:%S')} {a['StatusCode']}: {a['Description']}"


def service_rows(ecs: ECSClient, aas: ApplicationAutoScalingClient, prefix: str) -> list[ServiceRow]:
    """One row per worker lane; a missing service shows as -1 so it is never silently skipped."""
    names = [f"{prefix}-worker-{lane}" for lane in WORKER_LANES]
    found = {
        s["serviceName"]: s
        for s in ecs.describe_services(cluster=prefix, services=names)["services"]
        if s.get("status") == "ACTIVE"
    }
    rows: list[ServiceRow] = []
    for name in names:
        svc = found.get(name)
        if svc is None:
            rows.append(ServiceRow(name, -1, -1, -1, "missing", "-", "-", "-"))
            continue
        resource = f"service/{prefix}/{name}"
        targets = aas.describe_scalable_targets(ServiceNamespace="ecs", ResourceIds=[resource])[
            "ScalableTargets"
        ]
        bounds = f"{targets[0]['MinCapacity']}..{targets[0]['MaxCapacity']}" if targets else "-"
        policies = aas.describe_scaling_policies(ServiceNamespace="ecs", ResourceId=resource)[
            "ScalingPolicies"
        ]
        last = last_activity(aas, resource)
        primary = next((d for d in svc.get("deployments", []) if d.get("status") == "PRIMARY"), None)
        rows.append(
            ServiceRow(
                name,
                svc.get("desiredCount", 0),
                svc.get("runningCount", 0),
                svc.get("pendingCount", 0),
                str(primary.get("rolloutState", "-")) if primary else "-",
                bounds,
                scaling_mode({p["PolicyType"] for p in policies}),
                last,
            )
        )
    return rows


def queue_rows(sqs: SQSClient, prefix: str) -> list[QueueRow]:
    """One row per expected queue; a missing queue shows as -1 so it is never silently skipped."""
    rows: list[QueueRow] = []
    for lane in LANES:
        name = f"{prefix}-{lane}"
        try:
            url = sqs.get_queue_url(QueueName=name)["QueueUrl"]
        except sqs.exceptions.QueueDoesNotExist:
            rows.append(QueueRow(name, -1, -1, -1))
            continue
        attrs = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=list(QUEUE_ATTRS))["Attributes"]
        rows.append(QueueRow(name, *(int(attrs.get(a, "0")) for a in QUEUE_ATTRS)))
    return rows


def alarm_rows(cw: CloudWatchClient, prefix: str) -> list[AlarmRow]:
    rows: list[AlarmRow] = []
    for page in cw.get_paginator("describe_alarms").paginate(AlarmNamePrefix=f"{prefix}-"):
        for a in page.get("MetricAlarms", []):
            ts = a.get("StateUpdatedTimestamp")
            rows.append(
                AlarmRow(a["AlarmName"], a["StateValue"], ts.strftime("%Y-%m-%d %H:%M:%S") if ts else "-")
            )
    return sorted(rows, key=lambda r: r.name)


def _n(value: int) -> str:
    return "missing" if value < 0 else f"{value:,}"


def render(
    env: str, queues: list[QueueRow], alarms: list[AlarmRow], services: list[ServiceRow] | None = None
) -> str:
    """Aligned, monospace table. `!` marks anything that needs attention."""
    services = services or []
    width = max(
        [len(q.name) for q in queues] + [len(a.name) for a in alarms] + [len(v.name) for v in services] + [20]
    )
    out = [f"UC15 status · env {env} · {time.strftime('%Y-%m-%d %H:%M:%S %Z')}", ""]
    out.append(f"  {'QUEUE':<{width}}  {'VISIBLE':>9}  {'IN FLIGHT':>9}  {'DELAYED':>9}")
    for q in queues:
        flag = "!" if q.visible < 0 or (q.name.endswith("-dlq") and q.visible > 0) else " "
        out.append(f"{flag} {q.name:<{width}}  {_n(q.visible):>9}  {_n(q.in_flight):>9}  {_n(q.delayed):>9}")
    if services:
        out += [
            "",
            f"  {'SERVICE':<{width}}  {'DESIRED':>7}  {'RUNNING':>7}  {'PENDING':>7}  {'ROLLOUT':<11}  "
            f"{'TASKS':<6}  {'MODE':<12}  LAST SCALING ACTIVITY",
        ]
        for v in services:
            flag = "!" if v.desired < 0 or v.rollout == "FAILED" else " "
            out.append(
                f"{flag} {v.name:<{width}}  {_n(v.desired):>7}  {_n(v.running):>7}  {_n(v.pending):>7}  "
                f"{v.rollout:<11}  {v.bounds:<6}  {v.mode:<12}  {v.last_activity}"
            )
    out += ["", f"  {'ALARM':<{width}}  {'STATE':<17}  UPDATED"]
    if not alarms:
        out.append(f"  {'(none found)':<{width}}")
    for a in alarms:
        flag = "!" if a.state == "ALARM" else " "
        out.append(f"{flag} {a.name:<{width}}  {a.state:<17}  {a.updated}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="dev", choices=["dev", "staging"])
    parser.add_argument("--project", default="uc15")
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "ap-south-1"))
    parser.add_argument("--watch", type=float, metavar="SECONDS", help="refresh every N seconds")
    args = parser.parse_args(argv)

    session = boto3.Session(region_name=args.region)
    sqs, cw = session.client("sqs"), session.client("cloudwatch")
    ecs, aas = session.client("ecs"), session.client("application-autoscaling")
    prefix = f"{args.project}-{args.env}"
    while True:
        text = render(
            args.env, queue_rows(sqs, prefix), alarm_rows(cw, prefix), service_rows(ecs, aas, prefix)
        )
        if args.watch is None:
            sys.stdout.write(text + "\n")
            return 0
        sys.stdout.write("\033[2J\033[H" + text + "\n")
        sys.stdout.flush()
        time.sleep(args.watch)


if __name__ == "__main__":
    raise SystemExit(main())
