from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from proof_helpers import PRICING, burst_timeline, row

import recorder
import report

START = report.iso_to_ms("2026-12-14T10:00:00.000Z")


def make_run(run_id: str = "e2-burst-01", done: int = 40) -> report.Run:
    timeline = burst_timeline()
    timeline["run_id"] = run_id
    timeline["params"] = {
        "shape": "burst",
        "count": done,
        "concurrency": 64,
        "worker_concurrency": 2,
        "git_sha": "abc123def456",
        "scaling_mode": "step_visible",
    }
    timeline["cw"] = {"visible_1m": [[0.0, 0.0], [60_000.0, 5000.0], [120_000.0, 1800.0], [180_000.0, 0.0]]}
    timeline["events"] += [
        {"t": 150_000, "kind": "fis", "state": "started", "experiment": "E", "template": "T"}
    ]
    timeline["cost"] = recorder.cost_from_usage(
        {"FARGATE_SPOT": {"task_seconds": 600.0, "vcpu_seconds": 300.0, "gb_seconds": 600.0}}, PRICING, done
    )
    rows = [
        row(
            "DONE",
            t_uploaded=START + 10_000,
            t_done=START + 70_000 + i * 2500,
            end_to_end_ms=1000 + 50 * i,
            processing_ms=800,
        )
        for i in range(done)
    ] + [
        row("REJECTED", t_uploaded=START + 11_000, t_done=START + 80_000),
        row("FAILED", t_uploaded=START + 11_000, t_done=START + 130_000),
    ]
    summary = recorder.compute_summary(
        {**timeline, "latency_ms": recorder.latency_block(rows), "images": {"accepted": done + 2}}, rows
    )
    return report.Run(
        run_id,
        timeline,
        summary,
        rows,
        {"accepted": done + 2, "done": done, "rejected": 1, "failed": 1, "lost": 0},
    )


def test_outcomes_are_binned_by_completion_time_per_ten_seconds() -> None:
    rows = [row("DONE", t_done=START + ms) for ms in (1000, 9999, 10_000, 25_000)] + [
        row("REJECTED", t_done=START + 500),
        row("DONE", t_done=""),
    ]

    bins = report.bin_outcomes(rows, START)

    assert bins["DONE"] == [(0.0, 2), (10.0, 1), (20.0, 1)]
    assert bins["REJECTED"] == [(0.0, 1)] and bins["FAILED"] == []


def test_latency_per_minute_uses_done_images_only() -> None:
    rows = [
        row("DONE", t_done=START + 10_000, end_to_end_ms=100),
        row("DONE", t_done=START + 20_000, end_to_end_ms=300),
        row("DONE", t_done=START + 65_000, end_to_end_ms=900),
        row("REJECTED", t_done=START + 1, end_to_end_ms=5),
    ]

    assert report.latency_by_minute(rows, START) == [(0.0, 200.0, 290.0), (60.0, 900.0, 900.0)]


def test_markers_keep_alarms_scale_and_fis_only() -> None:
    events: list[dict[str, Any]] = [
        {"t": 61_000, "kind": "alarm", "name": "uc15-dev-live-visible", "state": "ALARM"},
        {"t": 65_000, "kind": "alarm", "name": "uc15-dev-live-visible", "state": "OK"},
        {"t": 62_000, "kind": "scale", "lane": "live", "from": 0, "to": 4},
        {"t": 70_000, "kind": "task", "state": "RUNNING"},
        {"t": 71_000, "kind": "service", "message": "m"},
        {"t": 90_000, "kind": "fis", "state": "started"},
    ]

    assert report.marker_events(events) == [
        (61.0, "live-visible ALARM", True),
        (65.0, "live-visible OK", False),
        (62.0, "live 0→4 tasks", True),
        (90.0, "FIS started", False),
    ]


def test_time_axis_switches_to_minutes_after_ten_minutes() -> None:
    assert report.time_axis(300) == (1.0, "s") and report.time_axis(601) == (60.0, "min")


def test_experiment_and_slug_from_run_ids() -> None:
    assert report.experiment_and_slug("e2-burst-01") == ("E2", "burst")
    assert report.experiment_and_slug("e7b-canary-02") == ("E7b", "canary")
    assert report.experiment_and_slug("e4-engine-size-1") == ("E4", "engine-size")
    assert report.experiment_and_slug("adhoc") == ("E?", "adhoc")


def test_images_csv_parser_converts_numbers() -> None:
    parsed = report.parse_images_csv(
        "image_id,status,t_done,end_to_end_ms,reason_code\ni1,DONE,5000,4000,\ni2,REJECTED,,,CORRUPT\n"
    )
    assert parsed[0]["t_done"] == 5000 and parsed[0]["end_to_end_ms"] == 4000
    assert parsed[1]["t_done"] == "" and parsed[1]["reason_code"] == "CORRUPT"


def test_kpi_rows_label_missing_values_and_unreconciled_runs() -> None:
    run = make_run()
    run.reconcile = None
    kpis = dict(report.kpi_rows(run))

    assert kpis["lost (reconcile)"] == "not reconciled"
    assert kpis["peak desired / running tasks"] == "4 / 4"
    assert kpis["first alarm after load"] == "61 s"
    assert kpis["cost per 1,000 images"].endswith("USD") and "n/a" not in kpis["cost estimate"]
    assert dict(report.kpi_rows(make_run()))["lost (reconcile)"] == "0"


def test_charts_are_written_as_svg_and_png_in_the_ui_palette(tmp_path: Path) -> None:
    written = report.draw_all(make_run(), tmp_path / "img", slo_ms=5000)

    names = sorted(p.name for p in written)
    assert names == sorted(f"e2-burst-01-{c}.{ext}" for c in report.CHARTS for ext in ("svg", "png"))
    assert all(p.stat().st_size > 1000 for p in written)
    svg = (tmp_path / "img" / "e2-burst-01-timeline.svg").read_text()
    assert report.TOKENS["paper"].lower() in svg.lower() and report.TOKENS["signal"].lower() in svg.lower()
    assert (tmp_path / "img" / "e2-burst-01-timeline.png").read_bytes().startswith(b"\x89PNG")
    assert "<script" not in svg


def test_charts_survive_a_run_without_images_or_samples(tmp_path: Path) -> None:
    run = make_run()
    run.rows = []
    run.timeline["samples"] = []

    written = report.draw_all(run, tmp_path, slo_ms=5000)

    assert {p.name for p in written} == {"e2-burst-01-cost.svg", "e2-burst-01-cost.png"}


def test_scaffold_follows_the_lab_report_template() -> None:
    text = report.scaffold([make_run("e2-burst-01"), make_run("e2-burst-02")], "E2", "Burst")

    assert text.startswith("# E2 — Burst\nRun IDs: e2-burst-01, e2-burst-02")
    for heading in (
        "## Question",
        "## Hypothesis",
        "## Setup",
        "## Result",
        "## Conclusion",
        "## What we changed because of this",
        "## Reproduce",
    ):
        assert heading in text
    assert (
        "![timeline](./img/e2-burst-01-timeline.svg)" in text
        and "![timeline](./img/e2-burst-02-timeline.svg)" in text
    )
    assert "| Metric | Run 1: e2-burst-01 | Run 2: e2-burst-02 |" in text
    assert "Git SHA: abc123def456" in text and "Date: 2026-12-14" in text
    assert 'make load RUN=e2-burst-01 SHAPE=burst ARGS="--count 40 --concurrency 64"' in text
    assert "make reconcile RUN=e2-burst-01 && make report RUN=e2-burst-01" in text
    assert "estimate" in text


def test_rerunning_the_report_refreshes_numbers_and_keeps_the_prose(tmp_path: Path) -> None:
    runs = [make_run(done=40)]
    path, how = report.write_report(runs, tmp_path, "E2", "burst", "Burst")
    assert "scaffolded" in how
    text = path.read_text().replace(
        "TODO(agent): the question, from docs/05-experiments.md.", "Does it scale from zero?"
    )
    path.write_text(text)

    path, how = report.write_report([make_run(done=60)], tmp_path, "E2", "burst", "Burst")

    refreshed = path.read_text()
    assert "refreshed" in how
    assert "Does it scale from zero?" in refreshed  # hand-written prose survives
    assert "| count | 60 |" in refreshed and "| count | 40 |" not in refreshed
    assert refreshed.count("<!-- report:begin result -->") == 1


def test_load_run_reads_the_local_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run = make_run()
    folder = tmp_path / run.run_id
    folder.mkdir()
    monkeypatch.setenv("UC15_RUNS_DIR", str(tmp_path))
    (folder / "timeline.json").write_text(json.dumps(run.timeline))
    (folder / "summary.json").write_text(json.dumps(run.summary))
    (folder / "images.csv").write_text("image_id,status,t_done,end_to_end_ms\ni1,DONE,5000,4000\n")
    (folder / "reconcile.json").write_text(json.dumps({"lost": 0}))

    loaded = report.load_run(run.run_id, "dev")

    assert loaded.reconcile == {"lost": 0} and loaded.rows[0]["end_to_end_ms"] == 4000
    assert loaded.start_ms == START
