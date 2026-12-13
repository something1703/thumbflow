from __future__ import annotations

import csv
import io
import json
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import boto3
import pytest
from moto import mock_aws
from proof_helpers import (
    ENV_VARS,
    PRICING,
    REGION,
    build_stack,
    burst_timeline,
    done_item,
    ledger_item,
    row,
    sample,
)

import recorder
from runlib import Targets, parse_client_log

T0 = 1_765_700_000_000  # recording start, epoch ms


def at(seconds: float) -> datetime:
    return datetime.fromtimestamp((T0 + seconds * 1000) / 1000, UTC)


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for k, v in ENV_VARS.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        yield


# --- stop condition and loop ----------------------------------------------------------------------


def test_is_active_ignores_dlq_contents() -> None:
    assert not recorder.is_active(sample(0, dlq=40))
    assert recorder.is_active(sample(0, visible=1))
    assert recorder.is_active(sample(0, in_flight=3))
    assert recorder.is_active(sample(0, running=1))
    assert recorder.is_active(sample(0, pending=1))


def test_idle_tracker_waits_for_activity_then_for_the_idle_period() -> None:
    tracker = recorder.IdleTracker(until_idle_s=300, start_timeout_s=900)

    assert tracker.update(0, sample(0)) is None  # idle before the load starts: keep waiting
    assert tracker.update(100, sample(100, visible=50)) is None
    assert tracker.update(200, sample(200, running=4)) is None
    assert tracker.update(400, sample(400)) is None  # idle clock starts at 400
    assert tracker.update(600, sample(600, running=1)) is None  # activity resets it
    assert tracker.update(700, sample(700)) is None
    assert tracker.update(999, sample(999)) is None
    assert tracker.update(1000, sample(1000)) == "idle"


def test_idle_tracker_gives_up_when_nothing_ever_happens() -> None:
    tracker = recorder.IdleTracker(until_idle_s=300, start_timeout_s=60)
    assert tracker.update(59, sample(59)) is None
    assert tracker.update(60, sample(60)) == "never_started"


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    def wait(self, timeout: float) -> bool:
        self.now += timeout
        return False


def test_record_loop_samples_on_a_fixed_schedule_until_idle() -> None:
    fake = FakeTime()
    script = [sample(0, visible=5), sample(0, visible=5, running=1), sample(0), sample(0), sample(0)]
    taken: list[int] = []

    def take(t_ms: int) -> dict[str, Any]:
        taken.append(t_ms)
        fake.now += 0.3  # each poll takes 300 ms; the schedule must not drift
        return {**script[min(len(taken) - 1, 4)], "t": t_ms}

    saved: list[dict[str, Any]] = []
    samples, reason = recorder.record_loop(
        take, recorder.IdleTracker(4, 100), recorder.LoopConfig(2.0, 100, fake.clock), saved.append, fake.wait
    )

    assert taken == [0, 2000, 4000, 6000, 8000]
    assert reason == "idle" and samples == saved


def test_record_loop_survives_a_failed_poll_and_honours_interrupt() -> None:
    fake = FakeTime()
    calls = {"n": 0}

    def take(t_ms: int) -> dict[str, Any]:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("throttled")
        return sample(t_ms, visible=1)

    stop = threading.Event()

    def wait(timeout: float) -> bool:
        fake.wait(timeout)
        if calls["n"] >= 4:
            stop.set()
        return stop.is_set()

    samples, reason = recorder.record_loop(
        take, recorder.IdleTracker(60, 60), recorder.LoopConfig(2.0, 100, fake.clock), lambda _: None, wait
    )

    assert reason == "interrupted"
    assert [s["t"] for s in samples] == [0, 4000, 6000]


def test_record_loop_stops_at_max_duration() -> None:
    fake = FakeTime()
    samples, reason = recorder.record_loop(
        lambda t: sample(t, visible=1),
        recorder.IdleTracker(60, 60),
        recorder.LoopConfig(2.0, 6.0, fake.clock),
        lambda _: None,
        fake.wait,
    )
    assert reason == "max_duration" and samples[-1]["t"] == 6000


def test_sample_once_reads_queues_dlqs_and_services(aws: None) -> None:
    targets = build_stack(with_services=True)
    sqs, ecs = boto3.client("sqs", region_name=REGION), boto3.client("ecs", region_name=REGION)
    for i in range(3):
        sqs.send_message(QueueUrl=targets.queue_urls["live"], MessageBody=str(i))
    sqs.send_message(QueueUrl=targets.dlq_urls["live"], MessageBody="dead")
    ecs.update_service(cluster="uc15-dev", service="uc15-dev-worker-live", desiredCount=2)

    with ThreadPoolExecutor(4) as pool:
        got = recorder.sample_once(pool, sqs, ecs, targets, 2000)

    assert got["t"] == 2000
    assert got["live"] == {"visible": 3, "in_flight": 0}
    assert got["backfill"] == {"visible": 0, "in_flight": 0}
    assert got["dlq"] == {"live": 1, "backfill": 0}
    assert got["svc"]["live"]["desired"] == 2 and got["svc"]["backfill"]["desired"] == 0


# --- CloudWatch -----------------------------------------------------------------------------------


def test_metric_queries_cover_depth_tasks_and_latency(aws: None) -> None:
    targets = build_stack()
    queries = {q["Id"]: q["MetricStat"] for q in recorder.metric_queries(targets)}

    assert set(queries) == {
        "visible_1m", "oldest_age_1m", "running_tasks_1m", "desired_tasks_1m",
        "e2e_p50_1m", "e2e_p95_1m", "processing_p50_1m", "processing_p95_1m",
    }  # fmt: skip
    visible = queries["visible_1m"]
    assert visible["Metric"]["Namespace"] == "AWS/SQS" and visible["Period"] == 60
    assert {"Name": "QueueName", "Value": "uc15-dev-live"} in visible["Metric"]["Dimensions"]
    assert queries["running_tasks_1m"]["Metric"]["Namespace"] == "ECS/ContainerInsights"
    assert (
        queries["e2e_p95_1m"]["Stat"] == "p95"
        and queries["e2e_p95_1m"]["Metric"]["MetricName"] == "EndToEndMs"
    )


def test_parse_metric_results_orders_points_and_offsets_time() -> None:
    results = [
        {"Id": "visible_1m", "Timestamps": [at(120), at(60)], "Values": [9.0, 4.0]},
        {"Id": "running_tasks_1m", "Timestamps": [], "Values": []},
    ]

    parsed = recorder.parse_metric_results(results, T0)

    assert parsed["visible_1m"] == [[60000.0, 4.0], [120000.0, 9.0]]
    assert parsed["running_tasks_1m"] == []


# --- events ---------------------------------------------------------------------------------------


def history_item(name: str, seconds: float, old: str, new: str) -> dict[str, Any]:
    data = {
        "version": "1.0",
        "oldState": {"stateValue": old},
        "newState": {"stateValue": new, "stateReason": "threshold"},
    }
    return {
        "AlarmName": name,
        "Timestamp": at(seconds),
        "HistoryData": json.dumps(data),
        "HistorySummary": f"Alarm updated from {old} to {new}",
    }


def test_alarm_history_becomes_events_inside_the_window_for_our_alarms_only() -> None:
    items = [
        history_item("uc15-dev-live-visible", 61, "OK", "ALARM"),
        history_item("uc15-dev-live-visible", 400, "ALARM", "OK"),
        history_item("someone-else", 70, "OK", "ALARM"),
        history_item("uc15-dev-live-drained", -50, "OK", "ALARM"),
        {
            "AlarmName": "uc15-dev-live-oldest-age",
            "Timestamp": at(30),
            "HistorySummary": "Alarm updated from OK to ALARM",
        },
    ]

    events = recorder.parse_alarm_history(items, lambda n: n.startswith("uc15-dev-"), T0, T0 + 600_000)

    assert [(e["t"], e["name"], e["state"]) for e in events] == [
        (30000, "uc15-dev-live-oldest-age", "ALARM"),
        (61000, "uc15-dev-live-visible", "ALARM"),
        (400000, "uc15-dev-live-visible", "OK"),
    ]
    assert events[1]["from"] == "OK" and events[1]["reason"] == "threshold"


def test_scaling_activities_get_from_to_and_cause() -> None:
    samples = [sample(0), sample(60000, desired=0), sample(66000, desired=1), sample(90000, desired=5)]
    activities = [
        {
            "StartTime": at(64),
            "Description": "Setting desired count to 1.",
            "StatusCode": "Successful",
            "Cause": "monitor alarm uc15-dev-live-from-zero in state ALARM triggered policy x",
        },
        {
            "StartTime": at(91),
            "Description": "Setting desired count to 8.",
            "StatusCode": "Successful",
            "Cause": "step",
        },
        {"StartTime": at(95), "Description": "Successfully set desired count", "StatusCode": "Successful"},
        {"StartTime": at(-5), "Description": "Setting desired count to 3.", "StatusCode": "Successful"},
    ]

    events = recorder.parse_scaling_activities(activities, "live", samples, T0, T0 + 600_000)

    assert [(e["t"], e["from"], e["to"]) for e in events] == [(64000, 0, 1), (91000, 5, 8)]
    assert events[0]["lane"] == "live" and "from-zero" in events[0]["cause"]


def ecs_task(arn: str, started: float, stopped: float | None, capacity: str, **more: Any) -> dict[str, Any]:
    """A DescribeTasks entry; keywords: pull (pullStartedAt seconds), reason (stoppedReason)."""
    pull, reason = more.pop("pull", None), more.pop("reason", "")
    task: dict[str, Any] = {
        "taskArn": f"arn:aws:ecs:ap-south-1:1:task/uc15-dev/{arn}",
        "createdAt": at(started - 20),
        "startedAt": at(started),
        "capacityProviderName": capacity,
        "availabilityZone": "ap-south-1a",
        "cpu": "512",
        "memory": "1024",
    }
    if pull is not None:
        task["pullStartedAt"] = at(pull)
    if stopped is not None:
        task["stoppedAt"] = at(stopped)
        task["stoppedReason"] = reason
    return task


def test_task_runs_and_events() -> None:
    runs = recorder.task_runs(
        [ecs_task("aaa", 70, 300, "FARGATE_SPOT", pull=60, reason="Scaling activity initiated")], "live"
    )

    assert runs[0].billed_from_ms == T0 + 60_000 and runs[0].start_ms == T0 + 70_000
    events = recorder.task_events(runs, T0, T0 + 600_000)
    assert [(e["t"], e["state"], e["capacity"]) for e in events] == [
        (70000, "RUNNING", "FARGATE_SPOT"),
        (300000, "STOPPED", "FARGATE_SPOT"),
    ]
    assert events[1]["reason"] == "Scaling activity initiated"


def test_service_and_fis_events() -> None:
    services = [{"serviceName": "uc15-dev-worker-live", "events": [
        {"createdAt": at(65), "message": "(service uc15-dev-worker-live) has started 1 tasks"},
        {"createdAt": at(-500), "message": "old"},
    ]}]  # fmt: skip
    got = recorder.service_events(services, {"live": "uc15-dev-worker-live"}, T0, T0 + 600_000)
    assert [(e["t"], e["lane"]) for e in got] == [(65000, "live")]

    experiments = [
        {
            "id": "EXP1",
            "experimentTemplateId": "EXT1",
            "startTime": at(200),
            "endTime": at(260),
            "state": {"status": "completed"},
        }
    ]
    fis = recorder.fis_events(experiments, T0, T0 + 600_000)
    assert [(e["t"], e["state"]) for e in fis] == [(200000, "started"), (260000, "completed")]


# --- cost -----------------------------------------------------------------------------------------


def test_usage_clips_to_the_window_and_applies_the_one_minute_minimum() -> None:
    runs = recorder.task_runs(
        [
            ecs_task("a", 10, 110, "FARGATE_SPOT"),  # 100 s
            ecs_task("b", 100, 110, "FARGATE"),  # 10 s -> billed 60 s
            ecs_task("c", -500, 20, "FARGATE"),  # clipped to 20 s -> billed 60 s
            ecs_task("d", 590, None, "FARGATE_SPOT"),  # still running: clipped at window end (10 s) -> 60 s
        ],
        "live",
    )

    usage = recorder.usage_from_tasks(runs, T0, T0 + 600_000)

    assert usage["FARGATE_SPOT"]["task_seconds"] == pytest.approx(160)
    assert usage["FARGATE"]["task_seconds"] == pytest.approx(120)
    assert usage["FARGATE_SPOT"]["vcpu_seconds"] == pytest.approx(160 * 0.5)
    assert usage["FARGATE_SPOT"]["gb_seconds"] == pytest.approx(160 * 1.0)


def test_cost_estimate_discounts_spot_and_divides_per_thousand() -> None:
    usage = {
        "FARGATE": {"task_seconds": 3600.0, "vcpu_seconds": 1800.0, "gb_seconds": 3600.0},
        "FARGATE_SPOT": {"task_seconds": 3600.0, "vcpu_seconds": 1800.0, "gb_seconds": 3600.0},
    }

    cost = recorder.cost_from_usage(usage, PRICING, done=500)

    on_demand = 0.5 * 0.04 + 1.0 * 0.004  # one task-hour of 0.5 vCPU / 1 GB
    assert cost["usd_estimate"] == pytest.approx(on_demand + on_demand * 0.3, abs=1e-6)
    assert cost["per_1000_images_usd"] == pytest.approx(cost["usd_estimate"] * 2, abs=1e-5)
    assert cost["task_seconds"] == 7200 and cost["task_seconds_by_capacity"] == {
        "FARGATE": 3600.0,
        "FARGATE_SPOT": 3600.0,
    }
    assert "estimate" in cost["basis"]


def test_cost_without_prices_keeps_task_seconds_only() -> None:
    cost = recorder.cost_from_usage(
        {"FARGATE": {"task_seconds": 60.0, "vcpu_seconds": 30.0, "gb_seconds": 60.0}}, None, done=10
    )
    assert cost["usd_estimate"] is None and cost["task_seconds"] == 60


def test_usage_falls_back_to_the_samples() -> None:
    samples = [sample(0, running=2), sample(2000, running=2), sample(4000, running=0)]
    usage = recorder.usage_from_samples(samples, 512, 1024)
    assert usage["unknown"]["task_seconds"] == pytest.approx(8.0)  # 2 tasks x 2 s + 2 tasks x 2 s


# --- ledger ---------------------------------------------------------------------------------------


def test_images_csv_has_the_contract_columns_and_one_row_per_image() -> None:
    item = {
        "image_id": "i1",
        "status": "DONE",
        "t_uploaded": 5,
        "t_done": 9,
        "end_to_end_ms": 4,
        "src_bytes": 1000,
        "bytes_out": 40,
        "worker_arch": "arm64",
        "extra": "ignored",
    }
    text = recorder.images_csv(
        [
            recorder.image_row(item),
            recorder.image_row({"image_id": "i2", "status": "REJECTED", "reason_code": "CORRUPT"}),
        ]
    )

    rows = list(csv.DictReader(io.StringIO(text)))
    assert list(rows[0]) == list(recorder.IMAGES_CSV_COLUMNS)
    assert rows[0]["bytes_in"] == "1000" and rows[0]["worker_arch"] == "arm64"
    assert rows[1]["reason_code"] == "CORRUPT" and rows[1]["t_done"] == ""


def test_image_counts_use_the_client_log_and_include_dlq() -> None:
    client = parse_client_log([json.dumps({"image_id": f"i{i}", "outcome": "accepted"}) for i in range(10)])
    rows = [row("DONE")] * 6 + [row("REJECTED")] * 2 + [row("FAILED")]

    counts = recorder.image_counts(rows, client, dlq_visible=1)

    assert counts == {"accepted": 10, "done": 6, "rejected": 2, "failed": 1, "in_dlq": 1, "lost": 0}
    assert recorder.image_counts(rows, client, dlq_visible=0)["lost"] == 1
    assert recorder.image_counts(rows, None, 0)["accepted"] == 9


def test_latency_block_only_counts_done_images() -> None:
    rows = [row("DONE", end_to_end_ms=ms, processing_ms=ms // 2) for ms in (100, 200, 300, 400, 500)] + [
        row("REJECTED", end_to_end_ms=99999)
    ]
    block = recorder.latency_block(rows)
    assert block["e2e"] == {"p50": 300.0, "p95": 480.0, "p99": 496.0}
    assert block["processing"]["p50"] == 150.0 and set(block["processing"]) == {"p50", "p95"}


def test_peak_throughput_is_the_best_window() -> None:
    done = [0, 1000, 2000, 3000] + [100_000 + i * 100 for i in range(60)]  # a burst of 60 within 6 s
    assert recorder.peak_throughput(done, window_ms=30_000) == pytest.approx(2.0)
    assert recorder.peak_throughput([], 30_000) is None
    assert recorder.peak_throughput([5], 1000) == 1.0


# --- summary --------------------------------------------------------------------------------------


def test_scaling_kpis_are_relative_to_the_first_queued_message() -> None:
    kpis = recorder.scaling_kpis(burst_timeline())

    assert kpis["t_load_start_s"] == 10.0
    assert kpis["first_alarm_s"] == 61.0
    assert kpis["first_scale_s"] == 62.0
    assert kpis["first_running_task_s"] == 90.0
    assert kpis["peak_visible"] == 5000 and kpis["peak_desired"] == 4 and kpis["peak_running"] == 4
    assert kpis["drain_s"] == 120.0  # first sample with nothing queued after the peak: +130 s
    assert kpis["back_to_zero_s"] == 180.0 and kpis["scale_in_s"] == 60.0
    assert kpis["task_minutes"] > 0


def test_scaling_kpis_ignore_non_scale_out_alarms_and_missing_data() -> None:
    timeline = burst_timeline()
    timeline["events"] = [
        {"t": 20_000, "kind": "alarm", "name": "uc15-dev-live-dlq-not-empty", "state": "ALARM", "from": "OK"}
    ]
    kpis = recorder.scaling_kpis(timeline)
    assert kpis["first_alarm_s"] is None and kpis["first_scale_s"] is None
    assert recorder.scaling_kpis({**timeline, "samples": [], "events": []})["peak_visible"] == 0


def test_compute_summary_adds_throughput_and_wasted_task_minutes() -> None:
    timeline = burst_timeline()
    timeline["images"] = {"accepted": 4, "done": 4}
    rows = [
        row("DONE", t_uploaded=1000, t_done=61_000 + i * 1000, processing_ms=60_000, end_to_end_ms=60_000)
        for i in range(4)
    ]

    summary = recorder.compute_summary(timeline, rows)

    scaling = summary["scaling"]
    assert summary["run_id"] == "e2-burst-01" and summary["images"]["accepted"] == 4
    assert scaling["busy_task_minutes"] == pytest.approx(2.0)  # 4 min of processing / concurrency 2
    assert scaling["wasted_task_minutes"] == pytest.approx(max(scaling["task_minutes"] - 2.0, 0), abs=0.01)
    assert scaling["throughput_peak_img_s"] == pytest.approx(4 / 30, abs=0.01)
    assert scaling["throughput_avg_img_s"] == pytest.approx(4 / 63, abs=0.01)


def test_parse_params_and_experiment_ids() -> None:
    assert recorder.parse_params(["count=5000", "rate=2.5", "malware_gate=true", "note=hello world"]) == {
        "count": 5000, "rate": 2.5, "malware_gate": True, "note": "hello world",
    }  # fmt: skip
    with pytest.raises(SystemExit):
        recorder.parse_params(["oops"])
    assert [recorder.experiment_of(r) for r in ("e2-burst-01", "e7b-canary-01", "adhoc")] == [
        "E2",
        "E7b",
        None,
    ]


# --- enrichment end to end (moto for S3/DynamoDB, scripted clients for the rest) ------------------


class Paginated:
    def __init__(self, pages: list[dict[str, Any]]) -> None:
        self.pages = pages

    def paginate(self, **_: Any) -> Iterator[dict[str, Any]]:
        yield from self.pages


class FakeCloudWatch:
    def get_paginator(self, name: str) -> Paginated:
        if name == "get_metric_data":
            return Paginated(
                [{"MetricDataResults": [{"Id": "visible_1m", "Timestamps": [at(60)], "Values": [4000.0]}]}]
            )
        return Paginated([{"AlarmHistoryItems": [history_item("uc15-dev-live-visible", 71, "OK", "ALARM")]}])


class FakeEcs:
    def get_paginator(self, _: str) -> Paginated:
        return Paginated([{"taskArns": ["arn:aws:ecs:ap-south-1:1:task/uc15-dev/aaa"]}])

    def describe_tasks(self, **_: Any) -> dict[str, Any]:
        return {"tasks": [ecs_task("aaa", 100, 190, "FARGATE_SPOT")]}

    def describe_services(self, **_: Any) -> dict[str, Any]:
        return {
            "services": [
                {
                    "serviceName": "uc15-dev-worker-live",
                    "events": [{"createdAt": at(101), "message": "steady"}],
                }
            ]
        }

    def describe_task_definition(self, **_: Any) -> dict[str, Any]:
        return {
            "taskDefinition": {
                "cpu": "512",
                "memory": "1024",
                "runtimePlatform": {"cpuArchitecture": "ARM64"},
            }
        }


class FakeScaling:
    def get_paginator(self, _: str) -> Paginated:
        return Paginated(
            [
                {
                    "ScalingActivities": [
                        {
                            "StartTime": at(72),
                            "Description": "Setting desired count to 4.",
                            "StatusCode": "Successful",
                            "Cause": "x",
                        }
                    ]
                }
            ]
        )


class FakeFis:
    def get_paginator(self, _: str) -> Paginated:
        return Paginated([{"experiments": []}])


class FakeSsm:
    def get_parameters(self, Names: list[str]) -> dict[str, Any]:
        return {
            "Parameters": [
                {
                    "Name": n,
                    "Value": {"IMAGE_ENGINE": "vips", "WORKER_CONCURRENCY": "2", "SPEC_VERSION": "1"}[
                        n.rsplit("/", 1)[1]
                    ],
                }
                for n in Names
            ]
        }


def test_enricher_builds_a_contract_timeline(
    aws: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UC15_RUNS_DIR", str(tmp_path))
    targets: Targets = build_stack()
    s3 = boto3.client("s3", region_name=REGION)
    s3.put_object(Bucket="uc15-dev-site", Key="config.json", Body=json.dumps({"pricing": PRICING}).encode())
    s3.put_object(
        Bucket="uc15-dev-runs",
        Key="runs/e2-burst-01/client.jsonl",
        Body=b'{"image_id":"i1","outcome":"accepted"}\n{"image_id":"i2","outcome":"accepted"}\n',
    )
    table = boto3.resource("dynamodb", region_name=REGION).Table("uc15-dev-images")
    table.put_item(
        Item={
            **done_item("i1", "e2-burst-01"),
            "t_uploaded": 1000,
            "t_done": 5000,
            "end_to_end_ms": 4000,
            "processing_ms": 900,
            "src_bytes": 5000,
            "worker_arch": "arm64",
        }
    )
    table.put_item(Item=ledger_item("i2", "e2-burst-01", "REJECTED", reason_code="CORRUPT", t_uploaded=2000))
    clients = recorder.Clients(
        sqs=None,
        ecs=FakeEcs(),
        cw=FakeCloudWatch(),
        aas=FakeScaling(),
        fis=FakeFis(),
        s3=s3,
        ssm=FakeSsm(),
        table=table,
    )
    samples = [
        sample(0, visible=2),
        sample(70_000, visible=1, desired=0),
        sample(200_000, desired=1, running=1),
        sample(300_000),
    ]
    meta = {"run_id": "e2-burst-01", "started_at_ms": T0, "ended_at_ms": T0 + 300_000}

    timeline, rows = recorder.Enricher(targets, clients, meta, samples).build({"count": 2}, None)

    assert timeline["schema"] == 1 and timeline["experiment"] == "E2"
    assert timeline["started_at"] == recorder.ms_to_iso(T0)
    assert (
        timeline["params"]["task_cpu"] == 512
        and timeline["params"]["engine"] == "vips"
        and timeline["params"]["count"] == 2
    )
    assert timeline["cw"]["visible_1m"] == [[60000.0, 4000.0]]
    assert {e["kind"] for e in timeline["events"]} == {"alarm", "scale", "service", "task"}
    assert [e["t"] for e in timeline["events"]] == sorted(e["t"] for e in timeline["events"])
    scale = next(e for e in timeline["events"] if e["kind"] == "scale")
    assert (scale["from"], scale["to"]) == (0, 4)
    assert timeline["images"] == {
        "accepted": 2,
        "done": 1,
        "rejected": 1,
        "failed": 0,
        "in_dlq": 0,
        "lost": 0,
    }
    assert timeline["latency_ms"]["e2e"]["p50"] == 4000.0
    assert timeline["cost"]["usd_estimate"] is not None and timeline["cost"]["task_seconds_by_capacity"] == {
        "FARGATE_SPOT": 180.0
    }
    assert [r["image_id"] for r in rows] == ["i1", "i2"] and rows[0]["bytes_in"] == 5000
    assert timeline["warnings"] == []


def test_a_failing_source_becomes_a_warning_not_a_crash(
    aws: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UC15_RUNS_DIR", str(tmp_path))
    targets = build_stack()

    class Broken:
        def get_paginator(self, _: str) -> Any:
            raise RuntimeError("AccessDenied")

        def __getattr__(self, name: str) -> Any:
            raise RuntimeError(f"AccessDenied {name}")

    s3 = boto3.client("s3", region_name=REGION)
    table = boto3.resource("dynamodb", region_name=REGION).Table("uc15-dev-images")
    clients = recorder.Clients(
        sqs=None, ecs=Broken(), cw=Broken(), aas=Broken(), fis=Broken(), s3=s3, ssm=Broken(), table=table
    )
    meta = {"run_id": "e2-burst-01", "started_at_ms": T0, "ended_at_ms": T0 + 2000}

    timeline, rows = recorder.Enricher(targets, clients, meta, [sample(0, visible=1), sample(2000)]).build(
        {}, None
    )

    assert rows == [] and timeline["events"] == []
    assert any("CloudWatch metrics" in w for w in timeline["warnings"])
    assert any("alarm history" in w for w in timeline["warnings"])
    assert timeline["cost"]["usd_estimate"] is None


def test_write_outputs_writes_the_three_files(tmp_path: Path) -> None:
    timeline = burst_timeline()
    timeline["latency_ms"] = {"e2": {"p50": 1.0}}
    summary = recorder.write_outputs(
        tmp_path, timeline, [row("DONE", t_done=5000, t_uploaded=1000, end_to_end_ms=4000)]
    )

    assert sorted(p.name for p in tmp_path.iterdir()) == ["images.csv", "summary.json", "timeline.json"]
    assert json.loads((tmp_path / "timeline.json").read_text())["run_id"] == "e2-burst-01"
    assert json.loads((tmp_path / "summary.json").read_text()) == summary
    assert SimpleNamespace(**summary).scaling["peak_running"] == 4
