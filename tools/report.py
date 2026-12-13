"""Charts and lab-report scaffold for recorded runs (docs/phases/phase-5 5A.5, docs/05-experiments.md s4).

From runs/<run_id>/{timeline.json,images.csv,summary.json[,reconcile.json]} (local folder, else the runs
bucket) it writes, per run, four charts as SVG + PNG into docs/experiments/img/:
  <run_id>-timeline   real queue depth (2 s) vs what the autoscaler sees (1 min) vs tasks, with event markers
  <run_id>-latency    end-to-end p50 / p95 per minute, SLO line
  <run_id>-outcomes   done / rejected / failed per 10 s
  <run_id>-cost       the KPI and cost table
and scaffolds docs/experiments/E<N>-<slug>.md from the template. The generated Setup and Result sections sit
between `report:begin/end` markers: re-running refreshes the numbers and leaves the prose (Question,
Hypothesis, Conclusion) alone. Styling follows docs/04-ui-spec.md (paper, ink, one signal colour, mono).

Usage: python tools/report.py --run-id e2-burst-01 [--run-id e2-burst-02] [--experiment E2] [--slug burst]
       [--title "Burst with the required scaling policy"] [--slo-ms 5000] [--out docs/experiments] [--no-md]
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.figure import Figure
from matplotlib.transforms import Bbox

from runlib import ROOT, iso_to_ms, percentile, run_key, runs_dir
from runlib import log as _log

TOKENS = {
    "paper": "#F3F1EC",
    "ink": "#121212",
    "ink2": "#5B5A56",
    "rule": "#D6D2C8",
    "panel": "#E9E6DF",
    "signal": "#E8590C",
    "ok": "#1E6B45",
}
FONT_CANDIDATES = ("IBM Plex Mono", "DejaVu Sans Mono", "Menlo", "Courier New")
CHARTS = ("timeline", "latency", "outcomes", "cost")
NUMERIC_COLUMNS = (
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
    "attempts",
)


def log(message: str) -> None:
    _log("report", message)


# --- data -----------------------------------------------------------------------------------------


@dataclass
class Run:
    run_id: str
    timeline: dict[str, Any]
    summary: dict[str, Any]
    rows: list[dict[str, Any]]
    reconcile: dict[str, Any] | None

    @property
    def start_ms(self) -> int:
        return iso_to_ms(self.timeline["started_at"])


def parse_images_csv(text: str) -> list[dict[str, Any]]:
    """images.csv rows with the numeric columns converted ('' stays '')."""
    rows: list[dict[str, Any]] = []
    for raw in csv.DictReader(io.StringIO(text)):
        row: dict[str, Any] = dict(raw)
        for column in NUMERIC_COLUMNS:
            value = row.get(column, "")
            row[column] = int(float(value)) if value not in ("", None) else ""
        rows.append(row)
    return rows


def load_run(run_id: str, env: str) -> Run:
    """A recorded run from runs/<run_id>/ locally, else from the runs bucket."""
    folder = runs_dir() / run_id
    fetched: dict[str, str] = {}
    for name in ("timeline.json", "summary.json", "images.csv", "reconcile.json"):
        path = folder / name
        if path.exists():
            fetched[name] = path.read_text()
    if "timeline.json" not in fetched:
        import boto3

        from runlib import resolve_targets

        bucket = resolve_targets(env).runs_bucket
        s3 = boto3.client("s3")
        for name in ("timeline.json", "summary.json", "images.csv", "reconcile.json"):
            try:
                fetched[name] = (
                    s3.get_object(Bucket=bucket, Key=run_key(run_id, name))["Body"].read().decode()
                )
            except s3.exceptions.NoSuchKey:
                continue
    if "timeline.json" not in fetched:
        raise SystemExit(
            f"run {run_id!r} has no timeline.json locally or in the runs bucket (make record first)"
        )
    timeline = json.loads(fetched["timeline.json"])
    if "summary.json" in fetched:
        summary = json.loads(fetched["summary.json"])
    else:
        from recorder import compute_summary

        summary = compute_summary(timeline, parse_images_csv(fetched.get("images.csv", "")))
    return Run(
        run_id,
        timeline,
        summary,
        parse_images_csv(fetched.get("images.csv", "")),
        json.loads(fetched["reconcile.json"]) if "reconcile.json" in fetched else None,
    )


# --- chart data (pure) ----------------------------------------------------------------------------


def bin_outcomes(
    rows: list[dict[str, Any]], start_ms: int, width_ms: int = 10_000
) -> dict[str, list[tuple[float, int]]]:
    """Terminal outcomes per time bin by completion time: {status: [(bin start s, count)]}."""
    bins: dict[str, dict[int, int]] = {"DONE": {}, "REJECTED": {}, "FAILED": {}}
    for row in rows:
        if row["status"] not in bins or row["t_done"] == "":
            continue
        index = (int(row["t_done"]) - start_ms) // width_ms
        bins[row["status"]][index] = bins[row["status"]].get(index, 0) + 1
    return {
        status: sorted((i * width_ms / 1000, n) for i, n in counts.items()) for status, counts in bins.items()
    }


def latency_by_minute(
    rows: list[dict[str, Any]], start_ms: int
) -> list[tuple[float, float | None, float | None]]:
    """(minute start s, p50, p95) of end-to-end ms for DONE images, by completion minute."""
    groups: dict[int, list[float]] = {}
    for row in rows:
        if row["status"] == "DONE" and row["t_done"] != "" and row["end_to_end_ms"] != "":
            groups.setdefault((int(row["t_done"]) - start_ms) // 60_000, []).append(
                float(row["end_to_end_ms"])
            )
    return [(i * 60.0, percentile(v, 50), percentile(v, 95)) for i, v in sorted(groups.items())]


def total(sample: dict[str, Any], field: str) -> int:
    return sum(int(c.get(field, 0)) for c in sample.get("svc", {}).values())


def marker_events(events: list[dict[str, Any]]) -> list[tuple[float, str, bool]]:
    """(t seconds, label, is_attention) for alarm, scale and FIS events; task and service noise stays out."""
    out: list[tuple[float, str, bool]] = []
    for e in events:
        t = e["t"] / 1000
        if e["kind"] == "alarm":
            short = e["name"].split("-", 2)[-1] if e["name"].startswith("uc15-") else "alarm"
            out.append((t, f"{short} {e['state']}", e["state"] == "ALARM"))
        elif e["kind"] == "scale" and e.get("to") is not None:
            out.append((t, f"{e['lane']} {e.get('from', '?')}→{e['to']} tasks", True))
        elif e["kind"] == "fis":
            out.append((t, f"FIS {e['state']}", False))
    return out


def time_axis(duration_s: float) -> tuple[float, str]:
    """Divisor and unit label: seconds up to 10 minutes, minutes beyond."""
    return (1.0, "s") if duration_s <= 600 else (60.0, "min")


# --- drawing --------------------------------------------------------------------------------------


def register_fonts() -> str:
    """Pick IBM Plex Mono if it is installed (or in tools/fonts, UC15_FONT_DIR), else a monospace fallback."""
    for folder in filter(None, (os.environ.get("UC15_FONT_DIR"), str(ROOT / "tools" / "fonts"))):
        for path in Path(folder).glob("*.[to]tf"):
            font_manager.fontManager.addfont(str(path))
    available = {f.name for f in font_manager.fontManager.ttflist}
    return next((name for name in FONT_CANDIDATES if name in available), "monospace")


def apply_style() -> None:
    plt.rcParams.update(
        {
            "font.family": register_fonts(),
            "font.size": 8,
            "svg.fonttype": "none",
            "svg.hashsalt": "uc15",
            "figure.facecolor": TOKENS["paper"],
            "axes.facecolor": TOKENS["paper"],
            "savefig.facecolor": TOKENS["paper"],
            "axes.edgecolor": TOKENS["ink"],
            "axes.linewidth": 0.6,
            "axes.labelcolor": TOKENS["ink2"],
            "axes.titlesize": 9,
            "axes.titlelocation": "left",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "grid.color": TOKENS["rule"],
            "grid.linewidth": 0.5,
            "xtick.color": TOKENS["ink2"],
            "ytick.color": TOKENS["ink2"],
            "text.color": TOKENS["ink"],
            "legend.frameon": False,
            "legend.fontsize": 7.5,
            "hatch.linewidth": 0.5,
        }
    )


def chart_timeline(run: Run) -> Figure:
    samples = run.timeline["samples"]
    events = run.timeline["events"]
    scale, unit = time_axis((samples[-1]["t"] / 1000) if samples else 0)
    ts = [s["t"] / 1000 / scale for s in samples]
    fig, (depth, tasks) = plt.subplots(2, 1, figsize=(11, 6.5), sharex=True, height_ratios=(3, 2))
    fig.suptitle(f"{run.run_id}  ·  queue depth and tasks", x=0.01, ha="left", fontsize=10)
    depth.step(
        ts,
        [s.get("live", {}).get("visible", 0) for s in samples],
        where="post",
        color=TOKENS["ink"],
        lw=1.2,
        label="real depth, live queue (2 s samples)",
    )
    cw = run.timeline.get("cw", {}).get("visible_1m", [])
    if cw:
        depth.step(
            [p[0] / 1000 / scale for p in cw],
            [p[1] for p in cw],
            where="post",
            color=TOKENS["signal"],
            lw=1.2,
            ls="--",
            label="what the autoscaler sees (CloudWatch, 1 min)",
        )
    first_alarm, start = (
        run.summary.get("scaling", {}).get("first_alarm_s"),
        run.summary.get("scaling", {}).get("t_load_start_s", 0),
    )
    if first_alarm is not None:
        peak = max((s.get("live", {}).get("visible", 0) for s in samples), default=0) or 1
        x0, x1 = start / scale, (start + first_alarm) / scale
        depth.annotate(
            "",
            xy=(x1, peak * 0.9),
            xytext=(x0, peak * 0.9),
            arrowprops={"arrowstyle": "<->", "color": TOKENS["signal"], "lw": 0.9},
        )
        depth.text(
            x1,
            peak * 0.93,
            f"alarm after {first_alarm:g} s ",
            ha="right",
            color=TOKENS["signal"],
            fontsize=7.5,
        )
    depth.set_ylabel("messages visible")
    depth.legend(loc="upper right")
    tasks.step(
        ts,
        [total(s, "desired") for s in samples],
        where="post",
        color=TOKENS["ink2"],
        lw=1.0,
        ls="--",
        label="desired",
    )
    running = [total(s, "running") for s in samples]
    tasks.step(ts, running, where="post", color=TOKENS["ink"], lw=1.4, label="running")
    tasks.fill_between(
        ts,
        running,
        [r + total(s, "pending") for r, s in zip(running, samples, strict=True)],
        step="post",
        facecolor="none",
        edgecolor=TOKENS["ink2"],
        hatch="////",
        lw=0,
        label="pending",
    )
    tasks.set_ylabel("tasks")
    tasks.set_xlabel(f"time since recording started ({unit})")
    tasks.legend(loc="upper right")
    top = depth.get_ylim()[1]
    for index, (t, label, attention) in enumerate(sorted(marker_events(events))):
        for axis in (depth, tasks):
            axis.axvline(t / scale, color=TOKENS["signal"] if attention else TOKENS["ink2"], lw=0.6, ls=":")
        # Stagger the labels over three heights so near-simultaneous events stay readable.
        depth.text(
            t / scale,
            top * (1.0 - 0.1 * (index % 3)),
            " " + label,
            va="top",
            ha="left",
            fontsize=6.5,
            color=TOKENS["ink2"],
            bbox={"facecolor": TOKENS["paper"], "edgecolor": "none", "pad": 0.5},
        )
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    return fig


def chart_latency(run: Run, slo_ms: float) -> Figure:
    points = latency_by_minute(run.rows, run.start_ms)
    fig, ax = plt.subplots(figsize=(11, 3.6))
    fig.suptitle(
        f"{run.run_id}  ·  end-to-end latency per minute (upload to done)", x=0.01, ha="left", fontsize=10
    )
    xs = [p[0] / 60 for p in points]
    nan = float("nan")
    ax.plot(
        xs,
        [nan if p[1] is None else p[1] for p in points],
        color=TOKENS["ink"],
        lw=1.4,
        marker="o",
        ms=2.5,
        label="p50",
    )
    ax.plot(
        xs,
        [nan if p[2] is None else p[2] for p in points],
        color=TOKENS["ink"],
        lw=1.2,
        ls="--",
        marker="o",
        ms=2.5,
        mfc=TOKENS["paper"],
        label="p95",
    )
    ax.axhline(slo_ms, color=TOKENS["signal"], lw=0.9, ls="-.", label=f"SLO {slo_ms / 1000:g} s")
    ax.set_xlabel("completion minute since recording started")
    ax.set_ylabel("ms")
    ax.legend(loc="upper left")
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    return fig


def chart_outcomes(run: Run) -> Figure:
    bins = bin_outcomes(run.rows, run.start_ms)
    fig, ax = plt.subplots(figsize=(11, 3.2))
    fig.suptitle(f"{run.run_id}  ·  outcomes per 10 s", x=0.01, ha="left", fontsize=10)
    bottom: dict[float, int] = {}
    style = {
        "DONE": (TOKENS["ink"], None),
        "REJECTED": (TOKENS["paper"], "////"),
        "FAILED": (TOKENS["signal"], None),
    }
    for status, series in bins.items():
        if not series:
            continue
        xs, ys = [p[0] for p in series], [p[1] for p in series]
        colour, hatch = style[status]
        ax.bar(
            xs,
            ys,
            width=9,
            align="edge",
            bottom=[bottom.get(x, 0) for x in xs],
            color=colour,
            edgecolor=TOKENS["ink"],
            hatch=hatch,
            lw=0.4,
            label=status.lower(),
        )
        for x, y in zip(xs, ys, strict=True):
            bottom[x] = bottom.get(x, 0) + y
    ax.set_xlabel("seconds since recording started (bin start)")
    ax.set_ylabel("images")
    ax.legend(loc="upper right")
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    return fig


def fmt(value: Any, unit: str = "") -> str:
    if value is None or value == "":
        return "n/a"
    if isinstance(value, float):
        text = f"{value:,.2f}".rstrip("0").rstrip(".")
    elif isinstance(value, int):
        text = f"{value:,}"
    else:
        text = str(value)
    return f"{text} {unit}".strip()


def round_or_none(value: float | None) -> int | None:
    return None if value is None else round(value)


def usd(value: float | None) -> str:
    return "n/a" if value is None else f"{value:,.4f} USD"


def kpi_rows(run: Run) -> list[tuple[str, str]]:
    """(label, value) pairs for the cost chart and the Result table of one run."""
    s, sc, images = run.summary, run.summary.get("scaling", {}), run.summary.get("images", {})
    lat, cost = s.get("latency_ms", {}), s.get("cost", {})
    rec = run.reconcile or {}
    return [
        ("images accepted", fmt(rec.get("accepted", images.get("accepted")))),
        (
            "done / rejected / failed",
            " / ".join(fmt(rec.get(k, images.get(k))) for k in ("done", "rejected", "failed")),
        ),
        ("lost (reconcile)", fmt(rec.get("lost")) if rec else "not reconciled"),
        ("first alarm after load", fmt(sc.get("first_alarm_s"), "s")),
        ("first scale action", fmt(sc.get("first_scale_s"), "s")),
        ("first new task running", fmt(sc.get("first_running_task_s"), "s")),
        ("peak visible messages", fmt(sc.get("peak_visible"))),
        ("peak desired / running tasks", f"{fmt(sc.get('peak_desired'))} / {fmt(sc.get('peak_running'))}"),
        ("drain time", fmt(sc.get("drain_s"), "s")),
        ("scale-in (empty to 0 tasks)", fmt(sc.get("scale_in_s"), "s")),
        (
            "task-minutes (wasted, est.)",
            f"{fmt(sc.get('task_minutes'))} ({fmt(sc.get('wasted_task_minutes'))})",
        ),
        (
            "throughput peak / avg",
            f"{fmt(sc.get('throughput_peak_img_s'))} / {fmt(sc.get('throughput_avg_img_s'))} img/s",
        ),
        (
            "e2e p50 / p95 / p99",
            " / ".join(fmt(round_or_none(lat.get("e2e", {}).get(k))) for k in ("p50", "p95", "p99")) + " ms",
        ),
        ("cost estimate", usd(cost.get("usd_estimate"))),
        ("cost per 1,000 images", usd(cost.get("per_1000_images_usd"))),
    ]


def chart_cost(run: Run) -> Figure:
    rows = kpi_rows(run)
    fig, ax = plt.subplots(figsize=(7.5, 0.3 * (len(rows) + 2)))
    ax.axis("off")
    table = ax.table(
        cellText=[[k, v] for k, v in rows],
        colLabels=["metric", run.run_id],
        cellLoc="left",
        colWidths=[0.55, 0.45],
        bbox=Bbox.from_bounds(0, 0.06, 1, 0.94),
    )
    table.auto_set_font_size(False)
    table.set_fontsize(8)
    for (row, _), cell in table.get_celld().items():
        cell.set_edgecolor(TOKENS["rule"])
        cell.set_linewidth(0.5)
        cell.set_facecolor(TOKENS["panel"] if row == 0 else TOKENS["paper"])
        cell.PAD = 0.04
    ax.text(
        0,
        0,
        "Cost is an estimate: Fargate vCPU/GB-seconds x published prices (config.json).",
        fontsize=6.5,
        color=TOKENS["ink2"],
        transform=ax.transAxes,
        va="bottom",
    )
    fig.subplots_adjust(left=0.02, right=0.98, top=0.98, bottom=0.02)
    return fig


def save(fig: Figure, base: Path) -> list[Path]:
    paths = [base.with_suffix(".svg"), base.with_suffix(".png")]
    base.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(paths[0], metadata={"Date": None})
    fig.savefig(paths[1], dpi=160)
    plt.close(fig)
    return paths


def draw_all(run: Run, img_dir: Path, slo_ms: float) -> list[Path]:
    apply_style()
    drawers: dict[str, Callable[[], Figure]] = {
        "timeline": lambda: chart_timeline(run),
        "latency": lambda: chart_latency(run, slo_ms),
        "outcomes": lambda: chart_outcomes(run),
        "cost": lambda: chart_cost(run),
    }
    written: list[Path] = []
    for name, draw in drawers.items():
        if name == "timeline" and not run.timeline["samples"]:
            log(f"{run.run_id}: no samples, skipping timeline")
            continue
        if name in ("latency", "outcomes") and not run.rows:
            log(f"{run.run_id}: no images.csv rows, skipping {name}")
            continue
        written += save(draw(), img_dir / f"{run.run_id}-{name}")
    return written


# --- lab report scaffold --------------------------------------------------------------------------

RUN_ID_PARTS = re.compile(r"^(e\d+b?)-([a-z0-9-]+?)(?:-\d+)?$")
BLOCK = "<!-- report:begin {name} -->\n{body}\n<!-- report:end {name} -->"
BLOCK_RE = re.compile(r"<!-- report:begin (\w+) -->\n.*?\n<!-- report:end \1 -->", re.DOTALL)


def experiment_and_slug(run_id: str) -> tuple[str, str]:
    match = RUN_ID_PARTS.match(run_id)
    return (match.group(1).upper().replace("B", "b"), match.group(2)) if match else ("E?", run_id)


def setup_table(runs: list[Run]) -> str:
    keys: list[str] = []
    for run in runs:
        keys += [k for k in run.timeline["params"] if k not in keys]
    head = "| Parameter | " + " | ".join(r.run_id for r in runs) + " |\n|---|" + "---|" * len(runs)
    lines = [head]
    for key in keys:
        cells = [fmt(r.timeline["params"].get(key)) for r in runs]
        lines.append(f"| {key} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def result_section(runs: list[Run]) -> str:
    parts = [
        f"![timeline](./img/{r.run_id}-timeline.svg)\n\n![latency](./img/{r.run_id}-latency.svg)\n\n![outcomes](./img/{r.run_id}-outcomes.svg)"
        for r in runs
    ]
    per_run = [dict(kpi_rows(r)) for r in runs]
    labels = [label for label, _ in kpi_rows(runs[0])]
    table = [
        "| Metric | " + " | ".join(f"Run {i + 1}: {r.run_id}" for i, r in enumerate(runs)) + " |",
        "|---|" + "---|" * len(runs),
    ]
    table += [f"| {label} | " + " | ".join(values[label] for values in per_run) + " |" for label in labels]
    estimate = "Cost is an estimate (Fargate task-seconds x published prices), not billing data."
    return "\n\n".join([*parts, "\n".join(table), estimate])


def load_args(params: dict[str, Any]) -> str:
    """The loadgen flags that reproduce the recorded shape."""
    shape = params.get("shape")
    pairs: list[tuple[str, Any]] = [("--count", params.get("count"))]
    if shape == "steady":
        pairs = [("--rate", params.get("rate")), ("--duration", params.get("duration_s"))]
    elif shape == "burst":
        pairs.append(("--concurrency", params.get("concurrency")))
    elif shape == "mix":
        pairs += [("--poison", params.get("poison")), ("--chaos", params.get("chaos"))]
    return " ".join(
        f"{flag} {value:g}" if isinstance(value, float) else f"{flag} {value}"
        for flag, value in pairs
        if value
    )


def scaffold(runs: list[Run], experiment: str, title: str) -> str:
    params = runs[0].timeline["params"]
    date = runs[0].timeline["started_at"][:10]
    shas = ", ".join(dict.fromkeys(str(r.timeline["params"].get("git_sha") or "?") for r in runs))
    first = runs[0].run_id
    reproduce = (
        f"make record RUN={first} &    # samples until the system is idle, then uploads runs/{first}/\n"
        f'make load RUN={first} SHAPE={params.get("shape", "burst")} ARGS="{load_args(params)}"\n'
        f"wait && make reconcile RUN={first} && make report RUN={first}"
    )
    blocks = {
        "setup": BLOCK.format(name="setup", body=setup_table(runs)),
        "result": BLOCK.format(name="result", body=result_section(runs)),
    }
    return (
        f"# {experiment} — {title}\n"
        f"Run IDs: {', '.join(r.run_id for r in runs)}        Git SHA: {shas}        Date: {date}\n\n"
        "## Question\nTODO(agent): the question, from docs/05-experiments.md.\n\n"
        "## Hypothesis\nTODO(agent): what we expected, written before reading the numbers.\n\n"
        f"## Setup\n{blocks['setup']}\n\n"
        f"## Result\n{blocks['result']}\n\n"
        "## Conclusion\nTODO(agent): what actually happened, with the numbers above.\n\n"
        '## What we changed because of this\nTODO(agent): ADRs or config changed, or "nothing".\n\n'
        f"## Reproduce\n```\n{reproduce}\n```\n"
    )


def refresh_blocks(existing: str, runs: list[Run]) -> str:
    """Replace only the generated blocks of an edited report; everything written by hand stays."""
    fresh = {
        "setup": BLOCK.format(name="setup", body=setup_table(runs)),
        "result": BLOCK.format(name="result", body=result_section(runs)),
    }
    return BLOCK_RE.sub(lambda m: fresh.get(m.group(1), m.group(0)), existing)


def write_report(runs: list[Run], out_dir: Path, experiment: str, slug: str, title: str) -> tuple[Path, str]:
    path = out_dir / f"{experiment}-{slug}.md"
    if path.exists():
        path.write_text(refresh_blocks(path.read_text(), runs))
        return path, "refreshed generated sections (prose untouched)"
    out_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(scaffold(runs, experiment, title))
    return path, "scaffolded (fill in Question, Hypothesis, Conclusion)"


# --- command line ---------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--run-id", action="append", required=True, help="repeat or comma-separate for comparisons"
    )
    parser.add_argument("--env", default="dev")
    parser.add_argument("--experiment", help="E2, E7b ... (default: from the first run id)")
    parser.add_argument("--slug", help="file name part: docs/experiments/E<N>-<slug>.md")
    parser.add_argument("--title")
    parser.add_argument("--slo-ms", type=float, default=5000.0, help="SLO line on the latency chart")
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "experiments")
    parser.add_argument("--no-md", action="store_true", help="charts only")
    args = parser.parse_args(argv)

    run_ids = [r for item in args.run_id for r in item.split(",") if r]
    runs = [load_run(run_id, args.env) for run_id in run_ids]
    experiment, slug = experiment_and_slug(run_ids[0])
    experiment, slug = args.experiment or experiment, args.slug or slug
    written: list[Path] = []
    for run in runs:
        written += draw_all(run, args.out / "img", args.slo_ms)
    if not args.no_md:
        path, how = write_report(
            runs, args.out, experiment, slug, args.title or slug.replace("-", " ").capitalize()
        )
        written.append(path)
        log(f"{path.name}: {how}")
    sys.stdout.write(
        "\n".join(str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p) for p in written) + "\n"
    )
    generated = datetime.now(UTC).strftime("%Y-%m-%d %H:%M")
    log(f"{len(written)} files written at {generated} UTC")
    return 0


if __name__ == "__main__":
    sys.exit(main())
