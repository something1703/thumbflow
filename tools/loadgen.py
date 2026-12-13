"""Load generator: uploads through the public API exactly like a browser (docs/phases/phase-5 5A.2).

Per image: POST {api}/v1/uploads (JSON), then a multipart POST of the returned presigned fields to S3
(`file` last).
Shapes:
  burst   --count N --concurrency C                  as fast as C parallel uploads allow
  steady  --rate R --duration T                      R uploads/s for T seconds (token bucket)
  mix     --count N --poison P --chaos K [--edge E]  N good + P poison + K chaos (+ E edge-refused), shuffled
  eicar   [--count N]                                the EICAR test string, built in memory (experiment E9)
Every outcome is appended to runs/<run_id>/client.jsonl (and uploaded to the runs bucket), which is what
reconcile compares with the ledger. Re-running with the same run id appends (E3: burst then steady).

Usage: python tools/loadgen.py burst --env dev --run-id e2-burst-01 --count 5000 --concurrency 64
       python tools/loadgen.py steady --run-id e1-baseline-01 --rate 1 --duration 100
       python tools/loadgen.py burst --remote ...        run it as the ECS task uc15-<env>-loadgen
Config precedence: flags > UC15_API_BASE / UC15_RUNS_BUCKET > terraform stack outputs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import random
import re
import sys
import time
from collections import Counter, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from runlib import (
    CorpusEntry,
    ms_to_iso,
    now_ms,
    percentile,
    read_manifest,
    run_dir,
    run_key,
    validate_run_id,
)
from runlib import log as _log

MAX_BYTES = 15 * 1024 * 1024
RETRYABLE = frozenset({429, 500, 502, 503, 504})
S3_ERROR_CODE = re.compile(r"<Code>([A-Za-z]+)</Code>")


def log(message: str) -> None:
    _log("loadgen", message)


def eicar_bytes() -> bytes:
    """The standard anti-malware test string, assembled at runtime: no file in the repository contains it."""
    head = "X5O!P%@AP[4\\PZX54(P^)7CC)7}$"
    tail = "-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    return (head + "EICAR" + tail).encode("ascii")


# --- rate limiting --------------------------------------------------------------------------------


class TokenBucket:
    """Token bucket that reserves tokens: concurrent callers queue behind each other at `rate` per second."""

    def __init__(
        self, rate: float, capacity: float = 1.0, clock: Callable[[], float] = time.monotonic
    ) -> None:
        if rate <= 0 or capacity <= 0:
            raise ValueError("rate and capacity must be positive")
        self.rate = rate
        self.capacity = capacity
        self._clock = clock
        self._tokens = capacity
        self._last = clock()

    def reserve(self, n: float = 1.0) -> float:
        """Take n tokens now; returns how long the caller must wait before using them (0 if available)."""
        now = self._clock()
        self._tokens = min(self.capacity, self._tokens + (now - self._last) * self.rate)
        self._last = now
        self._tokens -= n
        return 0.0 if self._tokens >= 0 else -self._tokens / self.rate

    async def acquire(
        self, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, n: float = 1.0
    ) -> None:
        wait = self.reserve(n)
        if wait > 0:
            await sleep(wait)


# --- planning -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Planned:
    file: str
    content_type: str
    kind: str  # good | poison | chaos | edge | eicar
    expected: str  # DONE | REJECTED | EDGE_REJECT | MALWARE
    size: int
    corpus: str = ""
    chaos: str = ""
    data: bytes | None = None


@dataclass(frozen=True)
class Shape:
    kind: str  # burst | steady | mix | eicar
    count: int = 0
    rate: float = 0.0
    duration: float = 0.0
    poison: int = 0
    chaos: int = 0
    edge: int = 0


def cycle(entries: list[CorpusEntry], n: int, rng: random.Random) -> list[CorpusEntry]:
    """n entries: the pool shuffled once (seeded), repeated as often as needed."""
    if n <= 0:
        return []
    if not entries:
        raise ValueError("corpus pool is empty (run `make corpus` first)")
    order = list(entries)
    rng.shuffle(order)
    return [order[i % len(order)] for i in range(n)]


def planned(entries: list[CorpusEntry], kind: str, corpus: str) -> list[Planned]:
    return [
        Planned(e.file, e.content_type, kind, e.expected_outcome, e.bytes, corpus, e.chaos) for e in entries
    ]


def build_plan(
    shape: Shape, pools: dict[str, tuple[str, list[CorpusEntry]]], rng: random.Random
) -> list[Planned]:
    """Ordered uploads for a shape. pools: role -> (corpus name, entries) for good/poison/chaos."""
    if shape.kind == "eicar":
        data = eicar_bytes()
        return [Planned("eicar.png", "image/png", "eicar", "MALWARE", len(data), data=data)] * max(
            1, shape.count
        )
    good_name, good = pools.get("good", ("", []))
    if shape.kind == "burst":
        return planned(cycle(good, shape.count, rng), "good", good_name)
    if shape.kind == "steady":
        return planned(cycle(good, math.ceil(shape.rate * shape.duration), rng), "good", good_name)
    if shape.kind != "mix":
        raise ValueError(f"unknown shape {shape.kind!r}")
    poison_name, poison = pools.get("poison", ("", []))
    chaos_name, chaos = pools.get("chaos", ("", []))
    plan = planned(cycle(good, shape.count, rng), "good", good_name)
    plan += planned(
        cycle([e for e in poison if e.expected_outcome == "REJECTED"], shape.poison, rng),
        "poison",
        poison_name,
    )
    plan += planned(
        cycle([e for e in poison if e.expected_outcome == "EDGE_REJECT"], shape.edge, rng),
        "edge",
        poison_name,
    )
    plan += planned(cycle(chaos, shape.chaos, rng), "chaos", chaos_name)
    rng.shuffle(plan)
    return plan


# --- corpus sources -------------------------------------------------------------------------------


class ByteCache:
    """Small insertion-ordered cache so cycling through a corpus does not refetch every image."""

    def __init__(self, budget: int = 128 * 1024 * 1024) -> None:
        self._items: dict[tuple[str, str], bytes] = {}
        self._size = 0
        self._budget = budget

    def get(self, key: tuple[str, str]) -> bytes | None:
        return self._items.get(key)

    def put(self, key: tuple[str, str], value: bytes) -> None:
        if len(value) > self._budget // 4:
            return
        while self._items and self._size + len(value) > self._budget:
            evicted = self._items.pop(next(iter(self._items)))
            self._size -= len(evicted)
        self._items[key] = value
        self._size += len(value)


class LocalCorpus:
    def __init__(self, root: Path) -> None:
        self.root = root

    def manifest(self, name: str) -> str:
        return (self.root / name / "manifest.csv").read_text()

    def fetch(self, name: str, file: str) -> bytes:
        return (self.root / name / file).read_bytes()


class S3Corpus:
    def __init__(self, s3: Any, bucket: str) -> None:
        self.s3, self.bucket = s3, bucket

    def manifest(self, name: str) -> str:
        body: bytes = self.s3.get_object(Bucket=self.bucket, Key=f"corpus/{name}/manifest.csv")["Body"].read()
        return body.decode()

    def fetch(self, name: str, file: str) -> bytes:
        body: bytes = self.s3.get_object(Bucket=self.bucket, Key=f"corpus/{name}/{file}")["Body"].read()
        return body


# --- uploading ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Options:
    api_url: str
    run_id: str
    retries: int = 4
    backoff_s: float = 0.5
    backoff_cap_s: float = 8.0
    lie_size: bool = False


class Uploader:
    """One upload = API grant + S3 POST, retried on throttling and 5xx, recorded as one client.jsonl line."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        options: Options,
        fetch: Callable[[Planned], Awaitable[bytes]],
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.client, self.opts, self._fetch, self.sleep = client, options, fetch, sleep
        self._rng = rng or random.Random()  # noqa: S311  (retry jitter, not security)

    def _delay(self, attempt: int, response: httpx.Response | None) -> float:
        header = response.headers.get("retry-after") if response is not None else None
        if header and header.isdigit():
            return min(float(header), self.opts.backoff_cap_s)
        base = min(self.opts.backoff_cap_s, self.opts.backoff_s * float(2 ** (attempt - 1)))
        return base * (0.5 + self._rng.random() / 2)

    async def _grant(self, item: Planned, size: int, codes: list[int]) -> tuple[dict[str, Any] | None, str]:
        """(grant JSON, "") on 201; (None, reason) on a refusal or after exhausting retries."""
        declared = min(max(size, 1), MAX_BYTES) if self.opts.lie_size else size
        body: dict[str, Any] = {
            "filename": item.file,
            "content_type": item.content_type,
            "size_bytes": declared,
            "run_id": self.opts.run_id,
        }
        if item.chaos:
            body["chaos"] = item.chaos
        reason = "api: no attempt"
        for attempt in range(1, self.opts.retries + 2):
            response: httpx.Response | None = None
            try:
                response = await self.client.post(self.opts.api_url, json=body)
                codes.append(response.status_code)
            except httpx.HTTPError as exc:
                codes.append(0)
                reason = f"api: {type(exc).__name__}"
            else:
                if response.status_code == 201:
                    grant: dict[str, Any] = response.json()
                    return grant, ""
                reason = f"api: {response.status_code} {_error_code(response)}"
                if response.status_code not in RETRYABLE:
                    return None, f"refused {reason}"
            if attempt <= self.opts.retries:
                await self.sleep(self._delay(attempt, response))
        return None, reason

    async def _post(
        self, grant: dict[str, Any], item: Planned, data: bytes, codes: list[int]
    ) -> tuple[bool, str]:
        """(True, "") when S3 answered 2xx; (False, "refused ...") on 4xx; (False, reason) after retries."""
        upload = grant["upload"]
        reason = "s3: no attempt"
        for attempt in range(1, self.opts.retries + 2):
            response: httpx.Response | None = None
            try:
                response = await self.client.post(
                    upload["url"], data=upload["fields"], files={"file": (item.file, data, item.content_type)}
                )
                codes.append(response.status_code)
            except httpx.HTTPError as exc:
                codes.append(0)
                reason = f"s3: {type(exc).__name__}"
            else:
                if 200 <= response.status_code < 300:
                    return True, ""
                match = S3_ERROR_CODE.search(response.text)
                reason = f"s3: {response.status_code} {match.group(1) if match else ''}".strip()
                if response.status_code < 500:
                    return False, f"refused {reason}"
            if attempt <= self.opts.retries:
                await self.sleep(self._delay(attempt, response))
        return False, reason

    async def upload(self, item: Planned) -> dict[str, Any]:
        data = item.data if item.data is not None else await self._fetch(item)
        record: dict[str, Any] = {
            "run_id": self.opts.run_id,
            "image_id": None,
            "file": item.file,
            "kind": item.kind,
            "expected": item.expected,
            "chaos": item.chaos or None,
            "bytes": len(data),
            "outcome": "error",
            "started_at": now_ms(),
            "accepted_at": None,
            "api_ms": None,
            "upload_ms": None,
            "http": {"api": [], "s3": []},
            "error": None,
        }
        t0 = time.monotonic()
        grant, reason = await self._grant(item, len(data), record["http"]["api"])
        record["api_ms"] = round((time.monotonic() - t0) * 1000)
        if grant is None:
            return _finish(record, reason)
        record["image_id"] = grant["image_id"]
        t1 = time.monotonic()
        ok, reason = await self._post(grant, item, data, record["http"]["s3"])
        record["upload_ms"] = round((time.monotonic() - t1) * 1000)
        if ok:
            record["outcome"] = "accepted"
            record["accepted_at"] = now_ms()
            return record
        return _finish(record, reason)


def _finish(record: dict[str, Any], reason: str) -> dict[str, Any]:
    refused = reason.startswith("refused ")
    record["outcome"] = "rejected_edge" if refused else "error"
    record["error"] = reason.removeprefix("refused ")
    return record


def _error_code(response: httpx.Response) -> str:
    try:
        return str(response.json()["error"]["code"])
    except (ValueError, KeyError, TypeError):
        return ""


# --- running --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Pacing:
    concurrency: int
    bucket: TokenBucket | None = None
    jitter_s: float = 0.0
    progress_every_s: float = 5.0


async def execute(
    plan: list[Planned],
    uploader: Uploader,
    pacing: Pacing,
    sink: Callable[[dict[str, Any]], None],
) -> list[dict[str, Any]]:
    """Upload the whole plan with `concurrency` parallel workers; a token bucket (if any) paces the starts."""
    if pacing.jitter_s > 0:
        await uploader.sleep(random.Random().uniform(0, pacing.jitter_s))  # noqa: S311  (start jitter)
    pending = deque(plan)
    records: list[dict[str, Any]] = []

    async def worker() -> None:
        while pending:
            item = pending.popleft()
            if pacing.bucket is not None:
                await pacing.bucket.acquire(uploader.sleep)
            record = await uploader.upload(item)
            records.append(record)
            sink(record)

    async def progress() -> None:
        while True:
            await asyncio.sleep(pacing.progress_every_s)
            counts = Counter(r["outcome"] for r in records)
            log(f"{len(records)}/{len(plan)} done {dict(counts)}")

    reporter = asyncio.create_task(progress())
    try:
        await asyncio.gather(*(worker() for _ in range(max(1, min(pacing.concurrency, len(plan))))))
    finally:
        reporter.cancel()
    return records


def summarize(records: list[dict[str, Any]], elapsed_s: float) -> dict[str, Any]:
    """KPIs of one loadgen phase."""
    codes: Counter[str] = Counter()
    for r in records:
        for stage in ("api", "s3"):
            codes.update(f"{stage}:{c}" for c in r["http"][stage])
    uploads = [
        float(r["upload_ms"]) for r in records if r["outcome"] == "accepted" and r["upload_ms"] is not None
    ]
    accepted = sum(1 for r in records if r["outcome"] == "accepted")
    p50, p95 = percentile(uploads, 50), percentile(uploads, 95)
    return {
        "attempted": len(records),
        "outcomes": dict(Counter(r["outcome"] for r in records)),
        "kinds": dict(Counter(r["kind"] for r in records)),
        "http": dict(sorted(codes.items())),
        "retried": sum(1 for r in records if len(r["http"]["api"]) > 1 or len(r["http"]["s3"]) > 1),
        "elapsed_s": round(elapsed_s, 2),
        "accepted_per_s": round(accepted / elapsed_s, 2) if elapsed_s > 0 else None,
        "upload_ms": {"p50": None if p50 is None else round(p50), "p95": None if p95 is None else round(p95)},
    }


def merge_phase(existing: dict[str, Any] | None, run_id: str, phase: dict[str, Any]) -> dict[str, Any]:
    """loadgen.json: params of the first phase at top level (recorder params), every phase listed."""
    document = existing or {"schema": 1, "run_id": run_id, "params": phase["params"], "phases": []}
    document["phases"].append(phase)
    return document


# --- remote ---------------------------------------------------------------------------------------

LOCAL_ONLY_FLAGS = {"--env", "--out", "--corpus-dir", "--api-base", "--runs-bucket"}


def remote_command(argv: list[str]) -> list[str]:
    """The container command: our argv without the flags that only make sense on the laptop."""
    command: list[str] = []
    skip = False
    for arg in argv:
        if skip:
            skip = False
            continue
        if arg == "--remote":
            continue
        if arg in LOCAL_ONLY_FLAGS:
            skip = True
            continue
        if arg.split("=", 1)[0] in LOCAL_ONLY_FLAGS:
            continue
        command.append(arg)
    return command


def run_remote(args: argparse.Namespace, argv: list[str], api_base: str, runs_bucket: str) -> int:
    """Run this tool as the ECS task `<prefix>-loadgen` (task definition from Terraform), wait for it."""
    import boto3

    from runlib import resolve_targets

    if args.corpus_dir:
        raise SystemExit("--remote cannot use --corpus-dir (the container reads the corpus from S3)")
    targets = resolve_targets(args.env)
    ecs = boto3.client("ecs")
    subnets = targets.network.get("public_subnet_ids") or targets.network.get("task_subnet_ids") or []
    response = ecs.run_task(
        cluster=targets.cluster,
        taskDefinition=f"{targets.prefix}-loadgen",
        launchType="FARGATE",
        count=1,
        startedBy="uc15-make-load-remote",
        propagateTags="TASK_DEFINITION",
        networkConfiguration={
            "awsvpcConfiguration": {
                "subnets": subnets,
                "securityGroups": [targets.network["worker_sg_id"]]
                if targets.network.get("worker_sg_id")
                else [],
                "assignPublicIp": "ENABLED",
            }
        },
        overrides={
            "containerOverrides": [
                {
                    "name": "loadgen",
                    "command": remote_command(argv),
                    "environment": [
                        {"name": "UC15_API_BASE", "value": api_base},
                        {"name": "UC15_RUNS_BUCKET", "value": runs_bucket},
                    ],
                }
            ]
        },
    )
    if response.get("failures") or not response.get("tasks"):
        log(f"run_task failed: {response.get('failures')}")
        return 1
    arn = response["tasks"][0]["taskArn"]
    log(f"started {arn}; client log will be s3://{runs_bucket}/{run_key(args.run_id, 'client.jsonl')}")
    last = ""
    while True:
        task = ecs.describe_tasks(cluster=targets.cluster, tasks=[arn])["tasks"][0]
        if task["lastStatus"] != last:
            last = task["lastStatus"]
            log(f"task {last}")
        if last == "STOPPED":
            break
        time.sleep(10)
    container = task["containers"][0]
    code = container.get("exitCode")
    log(f"exit code {code}; stopped: {task.get('stoppedReason')} {container.get('reason', '')}")
    return 0 if code == 0 else 1


# --- command line ---------------------------------------------------------------------------------


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--run-id", required=True)
    common.add_argument("--env", default="dev")
    common.add_argument(
        "--api-base",
        help="https://<cdn>/api (default: UC15_API_BASE, stack site_url + /api, else api_endpoint)",
    )
    common.add_argument("--runs-bucket", help="default: UC15_RUNS_BUCKET or the stack's runs bucket")
    common.add_argument("--corpus", default="mixed-v1", help="corpus set for good images")
    common.add_argument("--corpus-dir", type=Path, help="read corpora from this local folder instead of S3")
    common.add_argument("--concurrency", type=int)
    common.add_argument("--seed", type=int, default=15)
    common.add_argument("--jitter-s", type=float, default=2.0, help="random start delay in [0, N] seconds")
    common.add_argument("--retries", type=int, default=4)
    common.add_argument(
        "--lie-size", action="store_true", help="declare a valid size for edge files (tests the S3 policy)"
    )
    common.add_argument("--no-upload-log", action="store_true", help="keep client.jsonl local only")
    common.add_argument("--remote", action="store_true", help="run as the ECS task uc15-<env>-loadgen")
    common.add_argument("--strict", action="store_true", help="exit 1 if any upload ended in `error`")
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="shape", required=True)
    burst = sub.add_parser("burst", parents=[common])
    burst.add_argument("--count", type=int, required=True)
    burst.add_argument("--rate", type=float, default=0.0, help="optional cap in uploads/s")
    steady = sub.add_parser("steady", parents=[common])
    steady.add_argument("--rate", type=float, required=True)
    steady.add_argument("--duration", type=float, required=True)
    mix = sub.add_parser("mix", parents=[common])
    mix.add_argument("--count", type=int, required=True, help="good images")
    mix.add_argument("--poison", type=int, default=0)
    mix.add_argument("--chaos", type=int, default=0)
    mix.add_argument(
        "--edge", type=int, default=0, help="files the API/S3 policy must refuse (empty, too large)"
    )
    mix.add_argument("--rate", type=float, default=0.0)
    eicar = sub.add_parser("eicar", parents=[common])
    eicar.add_argument("--count", type=int, default=1)
    args = parser.parse_args(argv)
    validate_run_id(args.run_id)
    return args


def shape_of(args: argparse.Namespace) -> Shape:
    return Shape(
        kind=args.shape,
        count=getattr(args, "count", 0),
        rate=getattr(args, "rate", 0.0),
        duration=getattr(args, "duration", 0.0),
        poison=getattr(args, "poison", 0),
        chaos=getattr(args, "chaos", 0),
        edge=getattr(args, "edge", 0),
    )


def resolve_runtime(args: argparse.Namespace) -> tuple[str, str]:
    """(api_base, runs_bucket): flags, then environment, then terraform stack outputs."""
    api_base = args.api_base or os.environ.get("UC15_API_BASE") or ""
    bucket = args.runs_bucket or os.environ.get("UC15_RUNS_BUCKET") or ""
    if not (api_base and bucket):
        from runlib import resolve_targets

        targets = resolve_targets(args.env)
        bucket = bucket or targets.runs_bucket
        if not api_base:
            if targets.site_url:
                api_base = targets.site_url.rstrip("/") + "/api"
            elif targets.api_endpoint:
                # CloudFront off (ADR-035): the HTTP API directly; its routes are /v1/* without /api.
                api_base = targets.api_endpoint
            else:
                raise SystemExit(
                    "no API base: pass --api-base, set UC15_API_BASE or add stack output site_url"
                )
    return api_base.rstrip("/"), bucket


def load_pools(
    shape: Shape, corpus: str, source: LocalCorpus | S3Corpus
) -> dict[str, tuple[str, list[CorpusEntry]]]:
    """Manifests the shape needs: good images always, poison and chaos sets only for `mix`."""
    pools: dict[str, tuple[str, list[CorpusEntry]]] = {}
    if shape.kind in ("burst", "steady", "mix"):
        pools["good"] = (corpus, read_manifest(source.manifest(corpus)))
    if shape.kind == "mix" and shape.poison + shape.edge:
        pools["poison"] = ("poison-v1", read_manifest(source.manifest("poison-v1")))
    if shape.kind == "mix" and shape.chaos:
        pools["chaos"] = ("chaos-v1", read_manifest(source.manifest("chaos-v1")))
    return pools


def phase_params(
    args: argparse.Namespace, shape: Shape, planned_count: int, concurrency: int
) -> dict[str, Any]:
    """Parameters the recorder copies into timeline.json."""
    return {
        "shape": shape.kind,
        "count": planned_count,
        "concurrency": concurrency,
        "rate": shape.rate or None,
        "duration_s": shape.duration or None,
        "poison": shape.poison,
        "chaos": shape.chaos,
        "edge": shape.edge,
        "corpus": args.corpus,
        "seed": args.seed,
        "loadgen_where": "ecs" if os.environ.get("ECS_CONTAINER_METADATA_URI_V4") else "local",
    }


async def amain(args: argparse.Namespace, api_base: str, bucket: str) -> int:
    import boto3

    s3 = boto3.client("s3")
    shape = shape_of(args)
    source = LocalCorpus(args.corpus_dir) if args.corpus_dir else S3Corpus(s3, bucket)
    rng = random.Random(args.seed)  # noqa: S311  (reproducible plan, not security)
    plan = build_plan(shape, load_pools(shape, args.corpus, source), rng)

    cache = ByteCache()

    async def fetch(item: Planned) -> bytes:
        key = (item.corpus, item.file)
        cached = cache.get(key)
        if cached is None:
            cached = await asyncio.to_thread(source.fetch, item.corpus, item.file)
            cache.put(key, cached)
        return cached

    folder = run_dir(args.run_id)
    log_path = folder / "client.jsonl"
    if not log_path.exists() and not args.no_upload_log:
        existing = await asyncio.to_thread(_download, s3, bucket, run_key(args.run_id, "client.jsonl"))
        if existing:
            log_path.write_bytes(existing)
    concurrency = args.concurrency or {"burst": 64, "steady": 32, "mix": 32, "eicar": 1}[shape.kind]
    pacing = Pacing(
        concurrency,
        TokenBucket(shape.rate, capacity=max(1.0, min(shape.rate, 5.0))) if shape.rate > 0 else None,
        args.jitter_s,
    )
    options = Options(f"{api_base}/v1/uploads", args.run_id, retries=args.retries, lie_size=args.lie_size)
    started = now_ms()
    t0 = time.monotonic()
    log(f"{shape.kind}: {len(plan)} uploads, concurrency {concurrency}, run {args.run_id} -> {api_base}")
    limits = httpx.Limits(max_connections=concurrency + 8, max_keepalive_connections=concurrency + 8)
    with log_path.open("a") as handle:

        def sink(record: dict[str, Any]) -> None:
            handle.write(json.dumps(record, separators=(",", ":")) + "\n")
            handle.flush()

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(60.0, connect=10.0), limits=limits, headers={"user-agent": "uc15-loadgen/1"}
        ) as client:
            records = await execute(plan, Uploader(client, options, fetch), pacing, sink)
    summary = summarize(records, time.monotonic() - t0)
    phase = {
        "shape": shape.kind,
        "started_at": ms_to_iso(started),
        "ended_at": ms_to_iso(now_ms()),
        "params": phase_params(args, shape, len(plan), concurrency),
        "summary": summary,
    }
    meta_path = folder / "loadgen.json"
    previous = json.loads(meta_path.read_text()) if meta_path.exists() else None
    meta_path.write_text(json.dumps(merge_phase(previous, args.run_id, phase), indent=2) + "\n")
    if not args.no_upload_log:
        s3.upload_file(str(log_path), bucket, run_key(args.run_id, "client.jsonl"))
        s3.upload_file(str(meta_path), bucket, run_key(args.run_id, "loadgen.json"))
        log(f"uploaded client.jsonl and loadgen.json to s3://{bucket}/runs/{args.run_id}/")
    sys.stdout.write(json.dumps({"run_id": args.run_id, **summary}, indent=2) + "\n")
    return 1 if args.strict and summary["outcomes"].get("error") else 0


def _download(s3: Any, bucket: str, key: str) -> bytes | None:
    try:
        body: bytes = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    except s3.exceptions.NoSuchKey:
        return None
    return body


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    args = parse_args(raw)
    api_base, bucket = resolve_runtime(args)
    if args.remote:
        return run_remote(args, raw, api_base, bucket)
    try:
        return asyncio.run(amain(args, api_base, bucket))
    except KeyboardInterrupt:
        log("interrupted; client.jsonl keeps every finished upload")
        return 130


if __name__ == "__main__":
    sys.exit(main())
