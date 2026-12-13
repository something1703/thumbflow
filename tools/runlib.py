"""Shared helpers for the Phase 5 proof tooling (loadgen, recorder, reconcile, report, corpus).

Standard library + boto3 only, so the load generator container stays small.
Contracts: docs/02-contracts.md section 2 (S3 layout), 5 (ledger), 11 (run recording).
"""

from __future__ import annotations

import csv
import importlib
import io
import json
import math
import os
import re
import sys
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
RUN_ID_RE = re.compile(r"^[a-z0-9-]{3,40}$")
IMAGE_PREFIX_RE = re.compile(r"uploads/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/")
TERMINAL = frozenset({"DONE", "REJECTED", "FAILED"})
LANES = ("live", "backfill")


def log(tool: str, message: str) -> None:
    sys.stderr.write(f"[{tool} {time.strftime('%H:%M:%S')}] {message}\n")


def runs_dir() -> Path:
    """Local run files: git-ignored `runs/` (the loadgen container sets UC15_RUNS_DIR=/tmp/runs)."""
    return Path(os.environ.get("UC15_RUNS_DIR") or ROOT / "runs")


def validate_run_id(run_id: str) -> str:
    if not RUN_ID_RE.fullmatch(run_id):
        raise ValueError(f"run id {run_id!r} must match {RUN_ID_RE.pattern}")
    return run_id


def run_dir(run_id: str) -> Path:
    path = runs_dir() / validate_run_id(run_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def run_key(run_id: str, name: str) -> str:
    """S3 key of a run file in the runs bucket (contracts section 2)."""
    return f"runs/{validate_run_id(run_id)}/{name}"


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def ms_to_iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"


def iso_to_ms(value: str) -> int:
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)


def dt_to_ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)


# --- numbers --------------------------------------------------------------------------------------


def percentile(values: Sequence[float], q: float) -> float | None:
    """q-th percentile (0-100) by linear interpolation between closest ranks (numpy's default method)."""
    if not values:
        return None
    if not 0 <= q <= 100:
        raise ValueError("q must be within 0..100")
    ordered = sorted(values)
    rank = (len(ordered) - 1) * q / 100
    low, high = math.floor(rank), math.ceil(rank)
    return float(ordered[low] + (ordered[high] - ordered[low]) * (rank - low))


def latency_stats(values: Sequence[float], qs: Sequence[int] = (50, 95, 99)) -> dict[str, float | None]:
    """{"p50": .., "p95": .., "p99": ..} rounded to 0.1 ms; None for every key when there are no values."""
    out: dict[str, float | None] = {}
    for q in qs:
        p = percentile(values, q)
        out[f"p{q}"] = None if p is None else round(p, 1)
    return out


def plain(value: Any) -> Any:
    """DynamoDB values as JSON-friendly ones (Decimal -> int/float, recursively)."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [plain(v) for v in value]
    return value


# --- stack targets --------------------------------------------------------------------------------


def queue_name(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[1]


@dataclass(frozen=True)
class Targets:
    """What the tools need from the stack output (infra/stack/outputs.tf)."""

    env: str
    prefix: str
    region: str
    cluster: str
    services: dict[str, str]
    task_families: dict[str, str]
    queue_urls: dict[str, str]
    dlq_urls: dict[str, str]
    table_name: str
    runs_bucket: str
    thumbnails_bucket: str
    site_bucket: str | None
    max_tasks: dict[str, int]
    settings: dict[str, Any] = field(default_factory=dict)
    network: dict[str, Any] = field(default_factory=dict)
    site_url: str | None = None
    api_endpoint: str | None = None
    loadgen: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_outputs(cls, env: str, out: dict[str, Any]) -> Targets:
        settings = dict(out.get("settings") or {})
        services = {lane: out["worker_services"][lane]["service_name"] for lane in out["worker_services"]}
        families = {lane: out["worker_services"][lane]["task_family"] for lane in out["worker_services"]}
        buckets = out["bucket_names"]
        return cls(
            env=env,
            prefix=str(out.get("name_prefix") or f"uc15-{env}"),
            region=str(settings.get("region") or os.environ.get("AWS_REGION", "ap-south-1")),
            cluster=out["cluster_name"],
            services=services,
            task_families=families,
            queue_urls=dict(out["queue_urls"]),
            dlq_urls=dict(out["dlq_urls"]),
            table_name=out["table_name"],
            runs_bucket=buckets["runs"],
            thumbnails_bucket=buckets["thumbnails"],
            site_bucket=buckets.get("site"),
            max_tasks={
                "live": int(settings.get("max_tasks_live", 10)),
                "backfill": int(settings.get("max_tasks_backfill", 2)),
            },
            settings=settings,
            network=dict(out.get("network") or {}),
            site_url=out.get("site_url"),
            api_endpoint=out.get("api_endpoint"),
            loadgen=dict(out.get("loadgen") or {}),
        )

    def resource_id(self, lane: str) -> str:
        """Application Auto Scaling resource id of a worker service."""
        return f"service/{self.cluster}/{self.services[lane]}"


def resolve_targets(env: str) -> Targets:
    # uc15.py (terraform output lookup) is not in the loadgen image: load it on demand.
    stack_outputs = importlib.import_module("uc15").stack_outputs
    return Targets.from_outputs(env, stack_outputs(env))


# --- ledger ---------------------------------------------------------------------------------------


def fetch_ledger(table: Any, run_id: str, attributes: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """Every ledger item of a run via the by_run GSI (eventually consistent; projection ALL)."""
    kwargs: dict[str, Any] = {
        "IndexName": "by_run",
        "KeyConditionExpression": "run_id = :r",
        "ExpressionAttributeValues": {":r": run_id},
    }
    if attributes:
        kwargs["ExpressionAttributeNames"] = {f"#a{i}": name for i, name in enumerate(attributes)}
        kwargs["ProjectionExpression"] = ", ".join(f"#a{i}" for i in range(len(attributes)))
    items: list[dict[str, Any]] = []
    while True:
        page = table.query(**kwargs)
        items.extend(plain(i) for i in page["Items"])
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


# --- client log -----------------------------------------------------------------------------------


@dataclass
class ClientLog:
    records: list[dict[str, Any]]
    malformed: int = 0

    def ids(self, outcome: str) -> list[str]:
        return [str(r["image_id"]) for r in self.records if r.get("outcome") == outcome and r.get("image_id")]

    @property
    def accepted_ids(self) -> list[str]:
        return self.ids("accepted")

    def count(self, outcome: str) -> int:
        return sum(1 for r in self.records if r.get("outcome") == outcome)


def parse_client_log(lines: Iterable[str]) -> ClientLog:
    """Parse client.jsonl; blank and malformed lines are counted, never fatal."""
    records: list[dict[str, Any]] = []
    malformed = 0
    for line in lines:
        text = line.strip()
        if not text:
            continue
        try:
            record = json.loads(text)
        except json.JSONDecodeError:
            malformed += 1
            continue
        if isinstance(record, dict):
            records.append(record)
        else:
            malformed += 1
    return ClientLog(records, malformed)


def get_optional(s3: Any, bucket: str, key: str) -> bytes | None:
    try:
        body: bytes = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    except s3.exceptions.NoSuchKey:
        return None
    return body


def load_client_log(run_id: str, s3: Any | None = None, bucket: str | None = None) -> ClientLog | None:
    """client.jsonl from the local run folder, else from runs/<run_id>/ in the runs bucket."""
    local = runs_dir() / run_id / "client.jsonl"
    if local.exists():
        return parse_client_log(local.read_text().splitlines())
    if s3 is not None and bucket:
        data = get_optional(s3, bucket, run_key(run_id, "client.jsonl"))
        if data is not None:
            return parse_client_log(data.decode().splitlines())
    return None


# --- corpus manifest ------------------------------------------------------------------------------

MANIFEST_COLUMNS = (
    "file",
    "format",
    "content_type",
    "width",
    "height",
    "mp",
    "bytes",
    "has_gps",
    "orientation",
    "expected_outcome",
    "expected_reason",
    "chaos",
)
# expected_outcome values: DONE | REJECTED (worker rejects with expected_reason) | EDGE_REJECT (refused by the
# upload API or the presigned POST policy before anything is stored).


@dataclass(frozen=True)
class CorpusEntry:
    file: str
    format: str
    content_type: str
    width: int
    height: int
    mp: float
    bytes: int
    has_gps: bool
    orientation: int
    expected_outcome: str
    expected_reason: str = ""
    chaos: str = ""

    def row(self) -> list[str]:
        return [
            self.file,
            self.format,
            self.content_type,
            str(self.width),
            str(self.height),
            f"{self.mp:.3f}",
            str(self.bytes),
            "true" if self.has_gps else "false",
            str(self.orientation),
            self.expected_outcome,
            self.expected_reason,
            self.chaos,
        ]


def write_manifest(entries: Iterable[CorpusEntry]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(MANIFEST_COLUMNS)
    for entry in entries:
        writer.writerow(entry.row())
    return buffer.getvalue()


def read_manifest(text: str) -> list[CorpusEntry]:
    entries: list[CorpusEntry] = []
    for row in csv.DictReader(io.StringIO(text)):
        entries.append(
            CorpusEntry(
                file=row["file"],
                format=row["format"],
                content_type=row["content_type"],
                width=int(row["width"] or 0),
                height=int(row["height"] or 0),
                mp=float(row["mp"] or 0),
                bytes=int(row["bytes"] or 0),
                has_gps=row["has_gps"] == "true",
                orientation=int(row["orientation"] or 1),
                expected_outcome=row["expected_outcome"],
                expected_reason=row.get("expected_reason", ""),
                chaos=row.get("chaos", ""),
            )
        )
    return entries


# --- S3 helpers -----------------------------------------------------------------------------------


def put_bytes(s3: Any, bucket: str, key: str, body: bytes, content_type: str) -> None:
    s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType=content_type)


def put_json(s3: Any, bucket: str, key: str, document: Any) -> None:
    put_bytes(s3, bucket, key, (json.dumps(document, indent=2) + "\n").encode(), "application/json")
