"""Run recorder (docs/phases/phase-5 5A.3, contract docs/02-contracts.md section 11).

`record` samples the queues and worker services every 2 s until both are idle for `--until-idle` seconds (or
Ctrl-C), then enriches the samples with CloudWatch GetMetricData, alarm history, ECS service and task events,
Application Auto Scaling activities, FIS experiments and the ledger (`by_run`), and writes
runs/<run_id>/{timeline.json,images.csv,summary.json} locally and to the runs bucket.
`finalize` redoes the enrichment from the saved samples.jsonl (recorder crashed, metrics were late).

Usage: python tools/recorder.py record --env dev --run-id e2-burst-01 [--until-idle 300] [--param k=v ...]
       python tools/recorder.py finalize --env dev --run-id e2-burst-01
The cost figure is an ESTIMATE: Fargate task-seconds x the prices in config.json, not billing data.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

from runlib import (
    LANES,
    ClientLog,
    Targets,
    dt_to_ms,
    fetch_ledger,
    latency_stats,
    load_client_log,
    ms_to_iso,
    now_ms,
    put_bytes,
    put_json,
    resolve_targets,
    run_dir,
    run_key,
    validate_run_id,
)
from runlib import log as _log

SCHEMA = 1
QUEUE_ATTRS = ["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
IMAGES_CSV_COLUMNS = (
    "image_id",
    "status",
    "reason_code",
    "t_accepted",
    "t_uploaded",
    "t_scanned",
    "t_queued",
    "t_picked",
    "t_written",
    "t_done",
    "queue_wait_ms",
    "processing_ms",
    "end_to_end_ms",
    "bytes_in",
    "bytes_out",
    "worker_capacity",
    "worker_arch",
    "lane",
    "attempts",
)
LEDGER_ATTRIBUTES = (
    "image_id",
    "status",
    "reason_code",
    "t_accepted",
    "t_uploaded",
    "t_scanned",
    "t_queued",
    "t_picked",
    "t_written",
    "t_done",
    "queue_wait_ms",
    "processing_ms",
    "end_to_end_ms",
    "src_bytes",
    "bytes_out",
    "worker_capacity",
    "worker_arch",
    "lane",
    "attempts",
)
SCALE_OUT_ALARM = re.compile(r"(-visible|-from-zero|AlarmHigh.*)$")
DESIRED_COUNT = re.compile(r"desired count to (\d+)")
MIN_BILLED_SECONDS = 60


def log(message: str) -> None:
    _log("recorder", message)


# --- sampling -------------------------------------------------------------------------------------


def queue_counts(sqs: Any, url: str) -> tuple[int, int]:
    attrs = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=QUEUE_ATTRS)["Attributes"]
    return int(attrs["ApproximateNumberOfMessages"]), int(attrs["ApproximateNumberOfMessagesNotVisible"])


def service_counts(ecs: Any, targets: Targets) -> dict[str, dict[str, int]]:
    """desired/running/pending per lane; a lane whose service is missing reports zeros."""
    names = {lane: targets.services[lane] for lane in LANES if lane in targets.services}
    found = {
        s["serviceName"]: s
        for s in ecs.describe_services(cluster=targets.cluster, services=list(names.values()))["services"]
    }
    out: dict[str, dict[str, int]] = {}
    for lane, name in names.items():
        svc = found.get(name, {})
        out[lane] = {
            "desired": int(svc.get("desiredCount", 0)),
            "running": int(svc.get("runningCount", 0)),
            "pending": int(svc.get("pendingCount", 0)),
        }
    return out


def sample_once(pool: ThreadPoolExecutor, sqs: Any, ecs: Any, targets: Targets, t_ms: int) -> dict[str, Any]:
    """One 2-second sample (contract section 11): GetQueueAttributes x4 and DescribeServices in parallel."""
    queues = {lane: pool.submit(queue_counts, sqs, url) for lane, url in targets.queue_urls.items()}
    dlqs = {lane: pool.submit(queue_counts, sqs, url) for lane, url in targets.dlq_urls.items()}
    services = pool.submit(service_counts, ecs, targets)
    sample: dict[str, Any] = {"t": t_ms}
    for lane, future in queues.items():
        visible, in_flight = future.result()
        sample[lane] = {"visible": visible, "in_flight": in_flight}
    sample["dlq"] = {lane: future.result()[0] for lane, future in dlqs.items()}
    sample["svc"] = services.result()
    return sample


def is_active(sample: dict[str, Any]) -> bool:
    """Anything queued, in flight or running (DLQ contents do not count: they stay)."""
    for lane in LANES:
        queue = sample.get(lane) or {}
        if queue.get("visible", 0) or queue.get("in_flight", 0):
            return True
    return any(any(counts.values()) for counts in (sample.get("svc") or {}).values())


class IdleTracker:
    """Stop after activity, then `until_idle_s` of idle (or never active by start_timeout_s)."""

    def __init__(self, until_idle_s: float, start_timeout_s: float) -> None:
        self.until_idle_s = until_idle_s
        self.start_timeout_s = start_timeout_s
        self._seen_active = False
        self._idle_since: float | None = None

    def update(self, t_s: float, sample: dict[str, Any]) -> str | None:
        if is_active(sample):
            self._seen_active = True
            self._idle_since = None
            return None
        if not self._seen_active:
            return "never_started" if t_s >= self.start_timeout_s else None
        if self._idle_since is None:
            self._idle_since = t_s
        return "idle" if t_s - self._idle_since >= self.until_idle_s else None


@dataclass(frozen=True)
class LoopConfig:
    interval_s: float = 2.0
    max_duration_s: float = 4 * 3600.0
    clock: Callable[[], float] = time.monotonic


def record_loop(
    take: Callable[[int], dict[str, Any]],
    tracker: IdleTracker,
    config: LoopConfig,
    sink: Callable[[dict[str, Any]], None],
    wait: Callable[[float], bool],
) -> tuple[list[dict[str, Any]], str]:
    """Sample on a fixed schedule until idle, max duration or `wait` returns True (interrupt)."""
    clock = config.clock
    samples: list[dict[str, Any]] = []
    t0 = clock()
    deadline = t0
    errors = 0
    while True:
        elapsed = clock() - t0
        try:
            sample = take(round(elapsed * 1000))
        except Exception as exc:  # one failed poll must not end a multi-hour recording
            errors += 1
            log(f"sample failed ({type(exc).__name__}: {exc}); {errors} so far")
            if errors >= 30 and not samples:
                return samples, "errors"
        else:
            samples.append(sample)
            sink(sample)
            reason = tracker.update(elapsed, sample)
            if reason:
                return samples, reason
        if elapsed >= config.max_duration_s:
            return samples, "max_duration"
        deadline += config.interval_s
        if wait(max(0.0, deadline - clock())):
            return samples, "interrupted"


# --- CloudWatch -----------------------------------------------------------------------------------


def metric_queries(targets: Targets, period: int = 60) -> list[dict[str, Any]]:
    """GetMetricData queries for the 1-minute series: autoscaler view, tasks, latency percentiles."""
    from runlib import queue_name

    queue = queue_name(targets.queue_urls["live"])
    service = targets.services["live"]

    def query(qid: str, namespace: str, metric: str, dims: dict[str, str], stat: str) -> dict[str, Any]:
        return {
            "Id": qid,
            "MetricStat": {
                "Metric": {
                    "Namespace": namespace,
                    "MetricName": metric,
                    "Dimensions": [{"Name": k, "Value": v} for k, v in dims.items()],
                },
                "Period": period,
                "Stat": stat,
            },
            "ReturnData": True,
        }

    insights = {"ClusterName": targets.cluster, "ServiceName": service}
    lane = {"Lane": "live"}
    return [
        query("visible_1m", "AWS/SQS", "ApproximateNumberOfMessagesVisible", {"QueueName": queue}, "Maximum"),
        query("oldest_age_1m", "AWS/SQS", "ApproximateAgeOfOldestMessage", {"QueueName": queue}, "Maximum"),
        query("running_tasks_1m", "ECS/ContainerInsights", "RunningTaskCount", insights, "Average"),
        query("desired_tasks_1m", "ECS/ContainerInsights", "DesiredTaskCount", insights, "Average"),
        query("e2e_p50_1m", "UC15/Pipeline", "EndToEndMs", lane, "p50"),
        query("e2e_p95_1m", "UC15/Pipeline", "EndToEndMs", lane, "p95"),
        query("processing_p50_1m", "UC15/Pipeline", "ProcessingMs", lane, "p50"),
        query("processing_p95_1m", "UC15/Pipeline", "ProcessingMs", lane, "p95"),
    ]


def parse_metric_results(results: Iterable[dict[str, Any]], t0_ms: int) -> dict[str, list[list[float]]]:
    """GetMetricData results as {id: [[t_ms_since_start, value], ...]} sorted by time."""
    out: dict[str, list[list[float]]] = {}
    for result in results:
        points = sorted(zip(result.get("Timestamps", []), result.get("Values", []), strict=False))
        series = out.setdefault(result["Id"], [])
        series.extend([float(dt_to_ms(ts) - t0_ms), float(value)] for ts, value in points)
    return out


def collect_series(cw: Any, targets: Targets, start_ms: int, end_ms: int) -> dict[str, list[list[float]]]:
    results: list[dict[str, Any]] = []
    queries = metric_queries(targets)
    paginator = cw.get_paginator("get_metric_data")
    for page in paginator.paginate(
        MetricDataQueries=queries,
        StartTime=datetime.fromtimestamp(start_ms / 1000 - 60, UTC),
        EndTime=datetime.fromtimestamp(end_ms / 1000 + 60, UTC),
        ScanBy="TimestampAscending",
    ):
        results.extend(page["MetricDataResults"])
    return parse_metric_results(results, start_ms)


# --- events ---------------------------------------------------------------------------------------


def parse_alarm_history(
    items: Iterable[dict[str, Any]], include: Callable[[str], bool], start_ms: int, end_ms: int
) -> list[dict[str, Any]]:
    """StateUpdate history items as {"kind":"alarm"} events inside the window."""
    events: list[dict[str, Any]] = []
    for item in items:
        name = item["AlarmName"]
        at = dt_to_ms(item["Timestamp"])
        if not include(name) or not start_ms <= at <= end_ms:
            continue
        state, previous, reason = "", "", ""
        try:
            data = json.loads(item.get("HistoryData") or "{}")
            state = data["newState"]["stateValue"]
            previous = data.get("oldState", {}).get("stateValue", "")
            reason = data["newState"].get("stateReason", "")
        except (ValueError, KeyError, TypeError):
            match = re.search(r"from (\w+) to (\w+)", item.get("HistorySummary", ""))
            if match:
                previous, state = match.groups()
        if state:
            events.append(
                {
                    "t": at - start_ms,
                    "kind": "alarm",
                    "name": name,
                    "state": state,
                    "from": previous,
                    "reason": reason,
                }
            )
    return sorted(events, key=lambda e: e["t"])


def desired_before(samples: list[dict[str, Any]], t_ms: int, lane: str) -> int | None:
    """The desired count of a lane in the last sample at or before t_ms."""
    value: int | None = None
    for sample in samples:
        if sample["t"] > t_ms:
            break
        value = sample.get("svc", {}).get(lane, {}).get("desired", value)
    return value


def parse_scaling_activities(
    activities: Iterable[dict[str, Any]], lane: str, samples: list[dict[str, Any]], start_ms: int, end_ms: int
) -> list[dict[str, Any]]:
    """Application Auto Scaling activities as {"kind":"scale","from","to"} events."""
    events: list[dict[str, Any]] = []
    for activity in activities:
        at = dt_to_ms(activity["StartTime"])
        match = DESIRED_COUNT.search(activity.get("Description", ""))
        if not match or not start_ms <= at <= end_ms:
            continue
        t = at - start_ms
        events.append(
            {
                "t": t,
                "kind": "scale",
                "lane": lane,
                "from": desired_before(samples, t - 1, lane),
                "to": int(match.group(1)),
                "status": activity.get("StatusCode", ""),
                "cause": activity.get("Cause", ""),
            }
        )
    return sorted(events, key=lambda e: e["t"])


@dataclass(frozen=True)
class TaskRun:
    lane: str
    task: str
    capacity: str
    az: str
    start_ms: int
    billed_from_ms: int
    stop_ms: int | None
    cpu: int
    memory_mb: int
    stopped_reason: str = ""


def task_runs(tasks: Iterable[dict[str, Any]], lane: str) -> list[TaskRun]:
    """Fargate tasks from DescribeTasks. Billing starts at image pull (pullStartedAt), else at start."""
    runs: list[TaskRun] = []
    for task in tasks:
        began = task.get("startedAt") or task.get("createdAt")
        if began is None:
            continue
        stop = task.get("stoppedAt")
        runs.append(
            TaskRun(
                lane=lane,
                task=task["taskArn"].rsplit("/", 1)[1],
                capacity=task.get("capacityProviderName") or "FARGATE",
                az=task.get("availabilityZone", ""),
                start_ms=dt_to_ms(began),
                billed_from_ms=dt_to_ms(task.get("pullStartedAt") or began),
                stop_ms=dt_to_ms(stop) if stop else None,
                cpu=int(task.get("cpu") or 0),
                memory_mb=int(task.get("memory") or 0),
                stopped_reason=task.get("stoppedReason", ""),
            )
        )
    return runs


def task_events(runs: Iterable[TaskRun], start_ms: int, end_ms: int) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for run in runs:
        if start_ms <= run.start_ms <= end_ms:
            events.append(
                {
                    "t": run.start_ms - start_ms,
                    "kind": "task",
                    "task": run.task,
                    "lane": run.lane,
                    "state": "RUNNING",
                    "capacity": run.capacity,
                    "az": run.az,
                }
            )
        if run.stop_ms is not None and start_ms <= run.stop_ms <= end_ms:
            events.append(
                {
                    "t": run.stop_ms - start_ms,
                    "kind": "task",
                    "task": run.task,
                    "lane": run.lane,
                    "state": "STOPPED",
                    "capacity": run.capacity,
                    "az": run.az,
                    "reason": run.stopped_reason,
                }
            )
    return sorted(events, key=lambda e: e["t"])


def service_events(
    services: Iterable[dict[str, Any]], lanes: dict[str, str], start_ms: int, end_ms: int
) -> list[dict[str, Any]]:
    """ECS service events (e.g. "has started 4 tasks", steady state) inside the window."""
    by_name = {name: lane for lane, name in lanes.items()}
    events: list[dict[str, Any]] = []
    for svc in services:
        for event in svc.get("events", []):
            at = dt_to_ms(event["createdAt"])
            if start_ms <= at <= end_ms:
                events.append(
                    {
                        "t": at - start_ms,
                        "kind": "service",
                        "lane": by_name.get(svc["serviceName"], svc["serviceName"]),
                        "message": event["message"],
                    }
                )
    return sorted(events, key=lambda e: e["t"])


def fis_events(experiments: Iterable[dict[str, Any]], start_ms: int, end_ms: int) -> list[dict[str, Any]]:
    """FIS experiment start and end markers for experiments that overlap the window."""
    events: list[dict[str, Any]] = []
    for exp in experiments:
        begin, finish = exp.get("startTime"), exp.get("endTime")
        template = exp.get("experimentTemplateId", "")
        if begin and start_ms <= dt_to_ms(begin) <= end_ms:
            events.append(
                {
                    "t": dt_to_ms(begin) - start_ms,
                    "kind": "fis",
                    "state": "started",
                    "experiment": exp.get("id", ""),
                    "template": template,
                }
            )
        if finish and start_ms <= dt_to_ms(finish) <= end_ms:
            status = (exp.get("state") or {}).get("status", "")
            events.append(
                {
                    "t": dt_to_ms(finish) - start_ms,
                    "kind": "fis",
                    "state": status or "ended",
                    "experiment": exp.get("id", ""),
                    "template": template,
                }
            )
    return sorted(events, key=lambda e: e["t"])


# --- cost -----------------------------------------------------------------------------------------


def usage_from_tasks(runs: Iterable[TaskRun], start_ms: int, end_ms: int) -> dict[str, dict[str, float]]:
    """Per capacity provider: task-, vCPU- and GB-seconds clipped to the run window (60 s minimum)."""
    usage: dict[str, dict[str, float]] = {}
    for run in runs:
        begin, finish = max(run.billed_from_ms, start_ms), min(run.stop_ms or end_ms, end_ms)
        if finish <= begin:
            continue
        seconds = max((finish - begin) / 1000, MIN_BILLED_SECONDS)
        bucket = usage.setdefault(run.capacity, {"task_seconds": 0.0, "vcpu_seconds": 0.0, "gb_seconds": 0.0})
        bucket["task_seconds"] += seconds
        bucket["vcpu_seconds"] += seconds * run.cpu / 1024
        bucket["gb_seconds"] += seconds * run.memory_mb / 1024
    return usage


def usage_from_samples(
    samples: list[dict[str, Any]], cpu: int, memory_mb: int
) -> dict[str, dict[str, float]]:
    """Fallback when ECS no longer lists the stopped tasks: integrate running tasks over the 2 s samples."""
    seconds = 0.0
    for current, nxt in pairwise(samples):
        running = sum(c.get("running", 0) for c in current.get("svc", {}).values())
        seconds += running * min((nxt["t"] - current["t"]) / 1000, 10.0)
    return {
        "unknown": {
            "task_seconds": seconds,
            "vcpu_seconds": seconds * cpu / 1024,
            "gb_seconds": seconds * memory_mb / 1024,
        }
    }


def cost_from_usage(
    usage: dict[str, dict[str, float]], pricing: dict[str, Any] | None, done: int
) -> dict[str, Any]:
    """Estimate in USD from published prices (config.json `pricing`); Spot gets the assumed discount."""
    task_seconds = sum(u["task_seconds"] for u in usage.values())
    result: dict[str, Any] = {
        "task_seconds": round(task_seconds, 1),
        "task_seconds_by_capacity": {k: round(v["task_seconds"], 1) for k, v in sorted(usage.items())},
        "usd_estimate": None,
        "per_1000_images_usd": None,
        "basis": "estimate: Fargate vCPU/GB-seconds x published ARM prices; excludes SQS, S3, DDB, logs",
    }
    if not pricing:
        return result
    discount = float(pricing.get("spot_discount_assumed", 0))
    total = 0.0
    for capacity, u in usage.items():
        hourly = u["vcpu_seconds"] * float(pricing["fargate_arm_vcpu_hour"]) + u["gb_seconds"] * float(
            pricing["fargate_arm_gb_hour"]
        )
        total += hourly / 3600 * ((1 - discount) if capacity == "FARGATE_SPOT" else 1.0)
    result["usd_estimate"] = round(total, 6)
    result["per_1000_images_usd"] = round(total / done * 1000, 6) if done else None
    return result


# --- ledger ---------------------------------------------------------------------------------------


def image_row(item: dict[str, Any]) -> dict[str, Any]:
    row = {column: item.get(column, "") for column in IMAGES_CSV_COLUMNS}
    row["bytes_in"] = item.get("src_bytes", "")
    return row


def images_csv(rows: Iterable[dict[str, Any]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=IMAGES_CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def image_counts(rows: list[dict[str, Any]], client: ClientLog | None, dlq_visible: int) -> dict[str, int]:
    """Contract `images` block. `lost` is provisional (counts only); reconcile.json is authoritative."""
    by_status = {s: sum(1 for r in rows if r["status"] == s) for s in ("DONE", "REJECTED", "FAILED")}
    accepted = len(client.accepted_ids) if client else len(rows)
    lost = accepted - (by_status["DONE"] + by_status["REJECTED"] + by_status["FAILED"] + dlq_visible)
    return {
        "accepted": accepted,
        "done": by_status["DONE"],
        "rejected": by_status["REJECTED"],
        "failed": by_status["FAILED"],
        "in_dlq": dlq_visible,
        "lost": max(lost, 0),
    }


def latency_block(rows: list[dict[str, Any]]) -> dict[str, dict[str, float | None]]:
    done = [r for r in rows if r["status"] == "DONE"]
    e2e = [float(r["end_to_end_ms"]) for r in done if r["end_to_end_ms"] != ""]
    processing = [float(r["processing_ms"]) for r in done if r["processing_ms"] != ""]
    return {"e2e": latency_stats(e2e), "processing": latency_stats(processing, (50, 95))}


# --- summary --------------------------------------------------------------------------------------


def peak_throughput(done_ms: list[int], window_ms: int = 30_000) -> float | None:
    """Best images/s over any `window_ms` window (two-pointer over sorted completion times)."""
    if not done_ms:
        return None
    ordered = sorted(done_ms)
    best, low = 0, 0
    for high, t in enumerate(ordered):
        while t - ordered[low] >= window_ms:
            low += 1
        best = max(best, high - low + 1)
    return round(best / (window_ms / 1000), 2)


def _first(
    events: list[dict[str, Any]], predicate: Callable[[dict[str, Any]], bool], after_ms: int
) -> int | None:
    for event in events:
        if event["t"] >= after_ms and predicate(event):
            return int(event["t"])
    return None


def _secs(value_ms: int | None, base_ms: int) -> float | None:
    return None if value_ms is None else round((value_ms - base_ms) / 1000, 1)


def scaling_kpis(timeline: dict[str, Any]) -> dict[str, Any]:
    """Scale-out/in timings, relative to the first moment anything was queued (t_load_start)."""
    samples: list[dict[str, Any]] = timeline["samples"]
    events: list[dict[str, Any]] = timeline["events"]
    start = next((s["t"] for s in samples if is_active(s)), 0)
    live_total = [
        sum(s.get(lane, {}).get("visible", 0) + s.get(lane, {}).get("in_flight", 0) for lane in LANES)
        for s in samples
    ]
    peak_index = max(
        range(len(samples)), key=lambda i: samples[i].get("live", {}).get("visible", 0), default=0
    )
    drain_t = next((samples[i]["t"] for i in range(peak_index, len(samples)) if live_total[i] == 0), None)
    zero_t = None
    if drain_t is not None:
        zero_t = next(
            (
                s["t"]
                for s in samples
                if s["t"] >= drain_t and not any(c["desired"] or c["running"] for c in s["svc"].values())
            ),
            None,
        )
    first_alarm = _first(
        events,
        lambda e: e["kind"] == "alarm" and e["state"] == "ALARM" and bool(SCALE_OUT_ALARM.search(e["name"])),
        start,
    )
    first_scale = _first(
        events, lambda e: e["kind"] == "scale" and (e["from"] is None or e["to"] > e["from"]), start
    )
    first_running = _first(events, lambda e: e["kind"] == "task" and e["state"] == "RUNNING", start)
    task_seconds = sum(
        sum(c.get("running", 0) for c in a.get("svc", {}).values()) * min((b["t"] - a["t"]) / 1000, 10.0)
        for a, b in pairwise(samples)
    )
    return {
        "t_load_start_s": round(start / 1000, 1),
        "first_alarm_s": _secs(first_alarm, start),
        "first_scale_s": _secs(first_scale, start),
        "first_running_task_s": _secs(first_running, start),
        "peak_visible": max((s.get("live", {}).get("visible", 0) for s in samples), default=0),
        "peak_desired": max((sum(c["desired"] for c in s["svc"].values()) for s in samples), default=0),
        "peak_running": max((sum(c["running"] for c in s["svc"].values()) for s in samples), default=0),
        "drain_s": _secs(drain_t, start),
        "back_to_zero_s": _secs(zero_t, start),
        "scale_in_s": None if drain_t is None or zero_t is None else round((zero_t - drain_t) / 1000, 1),
        "task_minutes": round(task_seconds / 60, 2),
    }


def compute_summary(timeline: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The KPI subset used by the lab page, the report and the presentation (summary.json)."""
    kpis = scaling_kpis(timeline)
    done = [r for r in rows if r["status"] == "DONE"]
    done_ms = [int(r["t_done"]) for r in done if r["t_done"] != ""]
    start_ms = [int(r["t_uploaded"]) for r in done if r["t_uploaded"] != ""]
    span = (max(done_ms) - min(start_ms)) / 1000 if done_ms and start_ms else 0
    concurrency = float(timeline["params"].get("worker_concurrency") or 2)
    busy = sum(float(r["processing_ms"]) for r in done if r["processing_ms"] != "") / 1000 / 60 / concurrency
    kpis["throughput_peak_img_s"] = peak_throughput(done_ms)
    kpis["throughput_avg_img_s"] = round(len(done) / span, 2) if span > 0 else None
    kpis["busy_task_minutes"] = round(busy, 2)
    kpis["wasted_task_minutes"] = round(max(kpis["task_minutes"] - busy, 0), 2)
    return {
        "schema": SCHEMA,
        "run_id": timeline["run_id"],
        "experiment": timeline["experiment"],
        "started_at": timeline["started_at"],
        "ended_at": timeline["ended_at"],
        "duration_s": round((timeline["samples"][-1]["t"] if timeline["samples"] else 0) / 1000, 1),
        "params": timeline["params"],
        "images": timeline["images"],
        "latency_ms": timeline["latency_ms"],
        "scaling": kpis,
        "cost": timeline["cost"],
    }


def experiment_of(run_id: str) -> str | None:
    match = re.match(r"^e(\d+b?)-", run_id)
    return f"E{match.group(1)}" if match else None


# --- enrichment -----------------------------------------------------------------------------------


@dataclass
class Clients:
    sqs: Any
    ecs: Any
    cw: Any
    aas: Any
    fis: Any
    s3: Any
    ssm: Any
    table: Any


def make_clients(targets: Targets) -> Clients:
    import boto3

    session = boto3.Session(region_name=targets.region)
    return Clients(
        sqs=session.client("sqs"),
        ecs=session.client("ecs"),
        cw=session.client("cloudwatch"),
        aas=session.client("application-autoscaling"),
        fis=session.client("fis"),
        s3=session.client("s3"),
        ssm=session.client("ssm"),
        table=session.resource("dynamodb").Table(targets.table_name),
    )


def guarded(name: str, warnings: list[str], default: Any, fn: Callable[..., Any], *args: Any) -> Any:
    """Run an enrichment step; any AWS failure becomes a warning in timeline.json, never a lost recording."""
    try:
        return fn(*args)
    except Exception as exc:
        warnings.append(f"{name}: {type(exc).__name__}: {exc}")
        log(f"WARNING {name} failed: {type(exc).__name__}: {exc}")
        return default


def describe_all_tasks(ecs: Any, cluster: str, service: str) -> list[dict[str, Any]]:
    arns: list[str] = []
    for status in ("RUNNING", "STOPPED"):
        for page in ecs.get_paginator("list_tasks").paginate(
            cluster=cluster, serviceName=service, desiredStatus=status
        ):
            arns.extend(page["taskArns"])
    tasks: list[dict[str, Any]] = []
    for i in range(0, len(arns), 100):
        tasks.extend(ecs.describe_tasks(cluster=cluster, tasks=arns[i : i + 100])["tasks"])
    return tasks


def collect_params(
    targets: Targets, clients: Clients, run_id: str, extra: dict[str, Any], warnings: list[str]
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "scaling_mode": targets.settings.get("scaling_mode"),
        "malware_gate": targets.settings.get("malware_gate"),
        "chaos_hooks": targets.settings.get("chaos_hooks"),
        "private_networking": targets.settings.get("private_networking"),
        "env": targets.env,
        "max_tasks_live": targets.max_tasks.get("live"),
    }
    sha = subprocess.run(
        ["git", "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True, check=False
    ).stdout.strip()
    params["git_sha"] = sha or None

    def taskdef() -> None:
        described = clients.ecs.describe_task_definition(taskDefinition=targets.task_families["live"])[
            "taskDefinition"
        ]
        params["task_cpu"] = int(described["cpu"])
        params["task_mem"] = int(described["memory"])
        params["task_arch"] = described.get("runtimePlatform", {}).get("cpuArchitecture")

    def worker_settings() -> None:
        names = {
            f"/uc15/{targets.env}/worker/{v}": v
            for v in ("IMAGE_ENGINE", "WORKER_CONCURRENCY", "SPEC_VERSION")
        }
        response = clients.ssm.get_parameters(Names=list(names))
        for p in response["Parameters"]:
            key = names[p["Name"]]
            value: Any = p["Value"]
            params[{"IMAGE_ENGINE": "engine"}.get(key, key.lower())] = (
                int(value) if value.isdigit() else value
            )

    guarded("task definition", warnings, None, taskdef)
    guarded("worker parameters", warnings, None, worker_settings)
    local = run_dir(run_id) / "loadgen.json"
    if local.exists():
        params.update(json.loads(local.read_text()).get("params", {}))
    params.update(extra)
    return params


def load_pricing(
    clients: Clients, targets: Targets, path: Path | None, warnings: list[str]
) -> dict[str, Any] | None:
    def read() -> dict[str, Any] | None:
        if path is not None:
            text = path.read_text()
        else:
            if not targets.site_bucket:
                raise LookupError("no site bucket in stack outputs")
            text = (
                clients.s3.get_object(Bucket=targets.site_bucket, Key="config.json")["Body"].read().decode()
            )
        pricing = json.loads(text).get("pricing")
        return dict(pricing) if pricing else None

    return guarded("pricing (config.json)", warnings, None, read)  # type: ignore[no-any-return]


class Enricher:
    """Everything AWS knows about the run window, one guarded step at a time (a failed step is a warning)."""

    def __init__(
        self, targets: Targets, clients: Clients, meta: dict[str, Any], samples: list[dict[str, Any]]
    ) -> None:
        self.targets, self.clients, self.samples = targets, clients, samples
        self.run_id: str = meta["run_id"]
        self.start_ms: int = meta["started_at_ms"]
        self.end_ms: int = meta["ended_at_ms"]
        self.warnings: list[str] = []

    def include_alarm(self, name: str) -> bool:
        return name.startswith(f"{self.targets.prefix}-") or f"service/{self.targets.cluster}/" in name

    def alarm_events(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for page in self.clients.cw.get_paginator("describe_alarm_history").paginate(
            HistoryItemType="StateUpdate",
            StartDate=datetime.fromtimestamp(self.start_ms / 1000, UTC),
            EndDate=datetime.fromtimestamp(self.end_ms / 1000 + 1, UTC),
        ):
            items.extend(page["AlarmHistoryItems"])
        return parse_alarm_history(items, self.include_alarm, self.start_ms, self.end_ms)

    def lane_tasks(self, lane: str) -> list[TaskRun]:
        service = self.targets.services[lane]
        return task_runs(describe_all_tasks(self.clients.ecs, self.targets.cluster, service), lane)

    def lane_scaling(self, lane: str) -> list[dict[str, Any]]:
        pages = self.clients.aas.get_paginator("describe_scaling_activities").paginate(
            ServiceNamespace="ecs", ResourceId=self.targets.resource_id(lane)
        )
        activities = [a for page in pages for a in page["ScalingActivities"]]
        return parse_scaling_activities(activities, lane, self.samples, self.start_ms, self.end_ms)

    def ecs_service_events(self) -> list[dict[str, Any]]:
        described = self.clients.ecs.describe_services(
            cluster=self.targets.cluster, services=list(self.targets.services.values())
        )
        return service_events(described["services"], self.targets.services, self.start_ms, self.end_ms)

    def fis_experiment_events(self) -> list[dict[str, Any]]:
        experiments: list[dict[str, Any]] = []
        for page in self.clients.fis.get_paginator("list_experiments").paginate():
            for summary in page["experiments"]:
                if dt_to_ms(summary["creationTime"]) <= self.end_ms:
                    experiments.append(self.clients.fis.get_experiment(id=summary["id"])["experiment"])
        return fis_events(experiments, self.start_ms, self.end_ms)

    def ledger_rows(self) -> list[dict[str, Any]]:
        items = fetch_ledger(self.clients.table, self.run_id, LEDGER_ATTRIBUTES)
        return sorted(
            (image_row(i) for i in items),
            key=lambda r: (r["t_uploaded"] == "", r["t_uploaded"], r["image_id"]),
        )

    def build(
        self, extra: dict[str, Any], pricing_file: Path | None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """timeline.json (as a dict) and the images.csv rows."""
        w, t = self.warnings, self.targets
        params = collect_params(t, self.clients, self.run_id, extra, w)
        cw = guarded(
            "CloudWatch metrics", w, {}, collect_series, self.clients.cw, t, self.start_ms, self.end_ms
        )
        events: list[dict[str, Any]] = guarded("alarm history", w, [], self.alarm_events)
        tasks: list[TaskRun] = []
        for lane in t.services:
            tasks += guarded(f"ECS tasks {lane}", w, [], self.lane_tasks, lane)
            events += guarded(f"scaling activities {lane}", w, [], self.lane_scaling, lane)
        events += task_events(tasks, self.start_ms, self.end_ms)
        events += guarded("ECS service events", w, [], self.ecs_service_events)
        events += guarded("FIS experiments", w, [], self.fis_experiment_events)
        events.sort(key=lambda e: e["t"])
        rows: list[dict[str, Any]] = guarded("ledger (by_run)", w, [], self.ledger_rows)
        client = guarded("client log", w, None, load_client_log, self.run_id, self.clients.s3, t.runs_bucket)
        dlq_visible = sum(((self.samples[-1] if self.samples else {}).get("dlq") or {}).values())
        usage = usage_from_tasks(tasks, self.start_ms, self.end_ms)
        if not usage:
            cpu, mem = int(params.get("task_cpu") or 512), int(params.get("task_mem") or 1024)
            usage = usage_from_samples(self.samples, cpu, mem)
            w.append(
                "no ECS tasks listed for the window; cost uses 2 s samples (capacity unknown, on-demand)"
            )
        pricing = load_pricing(self.clients, t, pricing_file, w)
        timeline: dict[str, Any] = {
            "schema": SCHEMA,
            "run_id": self.run_id,
            "experiment": extra.get("experiment") or experiment_of(self.run_id),
            "started_at": ms_to_iso(self.start_ms),
            "ended_at": ms_to_iso(self.end_ms),
            "params": params,
            "samples": self.samples,
            "cw": cw,
            "events": events,
            "images": image_counts(rows, client, dlq_visible),
            "latency_ms": latency_block(rows),
            "cost": cost_from_usage(usage, pricing, sum(1 for r in rows if r["status"] == "DONE")),
            "warnings": w,
        }
        return timeline, rows


def write_outputs(folder: Path, timeline: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    summary = compute_summary(timeline, rows)
    (folder / "timeline.json").write_text(json.dumps(timeline, separators=(",", ":")) + "\n")
    (folder / "images.csv").write_text(images_csv(rows))
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def upload_outputs(clients: Clients, bucket: str, run_id: str, folder: Path) -> None:
    put_bytes(
        clients.s3,
        bucket,
        run_key(run_id, "timeline.json"),
        (folder / "timeline.json").read_bytes(),
        "application/json",
    )
    put_bytes(
        clients.s3, bucket, run_key(run_id, "images.csv"), (folder / "images.csv").read_bytes(), "text/csv"
    )
    put_json(
        clients.s3, bucket, run_key(run_id, "summary.json"), json.loads((folder / "summary.json").read_text())
    )


# --- command line ---------------------------------------------------------------------------------


def parse_params(pairs: list[str]) -> dict[str, Any]:
    """--param key=value (numbers and booleans are converted)."""
    out: dict[str, Any] = {}
    for pair in pairs:
        key, sep, raw = pair.partition("=")
        if not sep or not key:
            raise SystemExit(f"--param expects key=value, got {pair!r}")
        value: Any = raw
        if raw.lower() in ("true", "false"):
            value = raw.lower() == "true"
        else:
            for cast in (int, float):
                try:
                    value = cast(raw)
                    break
                except ValueError:
                    continue
        out[key] = value
    return out


def finalize(args: argparse.Namespace, targets: Targets, clients: Clients) -> int:
    folder = run_dir(args.run_id)
    meta = json.loads((folder / "meta.json").read_text())
    samples = [
        json.loads(line) for line in (folder / "samples.jsonl").read_text().splitlines() if line.strip()
    ]
    if args.enrich_delay > 0:
        log(f"waiting {args.enrich_delay:.0f}s for 1-minute and Container Insights metrics to land")
        time.sleep(args.enrich_delay)
    extra = parse_params(args.param)
    if args.experiment:
        extra["experiment"] = args.experiment
    timeline, rows = Enricher(targets, clients, meta, samples).build(extra, args.pricing_file)
    summary = write_outputs(folder, timeline, rows)
    if not args.no_upload:
        upload_outputs(clients, targets.runs_bucket, args.run_id, folder)
        log(f"uploaded to s3://{targets.runs_bucket}/runs/{args.run_id}/")
    for warning in timeline["warnings"]:
        log(f"warning: {warning}")
    sys.stdout.write(json.dumps({"summary": summary, "files": str(folder)}, indent=2) + "\n")
    return 0


def record(args: argparse.Namespace, targets: Targets, clients: Clients) -> int:
    folder = run_dir(args.run_id)
    started = now_ms()
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    tracker = IdleTracker(args.until_idle, args.start_timeout)
    log(f"recording {args.run_id} every {args.interval:g}s until idle for {args.until_idle:g}s")
    with (folder / "samples.jsonl").open("w") as handle, ThreadPoolExecutor(max_workers=8) as pool:

        def sink(sample: dict[str, Any]) -> None:
            handle.write(json.dumps(sample, separators=(",", ":")) + "\n")
            handle.flush()

        def take(t_ms: int) -> dict[str, Any]:
            return sample_once(pool, clients.sqs, clients.ecs, targets, t_ms)

        samples, reason = record_loop(
            take, tracker, LoopConfig(args.interval, args.max_duration), sink, stop.wait
        )
    ended = started + (samples[-1]["t"] if samples else 0)
    (folder / "meta.json").write_text(
        json.dumps(
            {
                "run_id": args.run_id,
                "env": targets.env,
                "started_at_ms": started,
                "ended_at_ms": ended,
                "stopped": reason,
            },
            indent=2,
        )
        + "\n"
    )
    log(f"stopped ({reason}) after {len(samples)} samples")
    if reason in ("never_started", "errors"):
        log("nothing was recorded; start the load after the recorder, and check AWS access")
        return 1
    return finalize(args, targets, clients)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--env", default="dev")
    common.add_argument("--run-id", required=True)
    common.add_argument("--experiment", help="E2, E7b ... (default: from the run id)")
    common.add_argument(
        "--param", action="append", default=[], metavar="KEY=VALUE", help="extra run parameter"
    )
    common.add_argument(
        "--pricing-file", type=Path, help="config.json to read prices from instead of the site bucket"
    )
    common.add_argument("--no-upload", action="store_true")
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    rec = sub.add_parser("record", parents=[common])
    rec.add_argument("--interval", type=float, default=2.0)
    rec.add_argument("--until-idle", type=float, default=300.0, help="stop after this many idle seconds")
    rec.add_argument(
        "--start-timeout", type=float, default=900.0, help="give up if nothing happens for this long"
    )
    rec.add_argument("--max-duration", type=float, default=4 * 3600.0)
    rec.add_argument("--enrich-delay", type=float, default=120.0, help="wait before reading 1-minute metrics")
    fin = sub.add_parser("finalize", parents=[common])
    fin.add_argument("--enrich-delay", type=float, default=0.0)
    args = parser.parse_args(argv)
    validate_run_id(args.run_id)
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    targets = resolve_targets(args.env)
    clients = make_clients(targets)
    return record(args, targets, clients) if args.command == "record" else finalize(args, targets, clients)


if __name__ == "__main__":
    sys.exit(main())
