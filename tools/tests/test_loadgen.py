from __future__ import annotations

import asyncio
import json
import random
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import boto3
import httpx
import pytest
from moto import mock_aws

import corpus
import loadgen
from runlib import ROOT, CorpusEntry, write_manifest

API = "https://cdn.example/api/v1/uploads"
S3_URL = "https://uc15-dev-originals.s3.ap-south-1.amazonaws.com/"


def rng(seed: int) -> random.Random:
    return random.Random(seed)  # noqa: S311  (reproducible test data)


def entry(name: str, outcome: str = "DONE", chaos: str = "", size: int = 10, reason: str = "") -> CorpusEntry:
    return CorpusEntry(name, "jpeg", "image/jpeg", 10, 10, 0.0001, size, False, 1, outcome, reason, chaos)


async def no_sleep(_: float) -> None:
    return None


# --- token bucket ---------------------------------------------------------------------------------


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_token_bucket_spaces_requests_at_the_rate() -> None:
    clock = FakeClock()
    bucket = loadgen.TokenBucket(rate=5, capacity=1, clock=clock)

    waits = [bucket.reserve() for _ in range(4)]

    assert waits == pytest.approx([0.0, 0.2, 0.4, 0.6])


def test_token_bucket_refills_with_time_but_never_beyond_capacity() -> None:
    clock = FakeClock()
    bucket = loadgen.TokenBucket(rate=2, capacity=3, clock=clock)
    assert [bucket.reserve() for _ in range(3)] == [0.0, 0.0, 0.0]
    assert bucket.reserve() == pytest.approx(0.5)
    clock.now += 100  # long idle: tokens cap at capacity (and the 0.5 s debt is repaid)
    assert [bucket.reserve() for _ in range(3)] == [0.0, 0.0, 0.0]
    assert bucket.reserve() > 0


def test_token_bucket_rejects_nonsense() -> None:
    with pytest.raises(ValueError, match="positive"):
        loadgen.TokenBucket(rate=0)


def test_token_bucket_acquire_sleeps_the_reserved_wait() -> None:
    clock = FakeClock()
    bucket = loadgen.TokenBucket(rate=10, capacity=1, clock=clock)
    slept: list[float] = []

    async def record(seconds: float) -> None:
        slept.append(seconds)

    async def go() -> None:
        for _ in range(3):
            await bucket.acquire(record)

    asyncio.run(go())
    assert slept == pytest.approx([0.1, 0.2])


# --- EICAR and the repository ---------------------------------------------------------------------


def test_eicar_string_is_the_standard_68_bytes() -> None:
    data = loadgen.eicar_bytes()
    assert len(data) == 68
    assert data.startswith(b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$")
    assert data.endswith(b"-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*")


def test_the_repository_never_contains_the_eicar_string() -> None:
    """Every file Git tracks or would add (ignored files excluded) is free of the test string."""
    listed = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        capture_output=True,
        check=False,
    )
    if listed.returncode != 0:
        pytest.skip("not a git checkout")
    needle = loadgen.eicar_bytes()
    paths = [ROOT / name for name in listed.stdout.decode().split("\0") if name]
    offenders = [str(p.relative_to(ROOT)) for p in paths if p.is_file() and needle in p.read_bytes()]
    assert offenders == []


# --- planning -------------------------------------------------------------------------------------


GOOD = [entry(f"g{i}.jpg") for i in range(5)]
POISON = [
    entry("bad1.jpg", "REJECTED", reason="CORRUPT"),
    entry("bad2.png", "REJECTED", reason="UNSUPPORTED_FORMAT"),
    entry("empty.jpg", "EDGE_REJECT", size=0, reason="EMPTY"),
]
CHAOS = [entry("c0.jpg", chaos="crash"), entry("c1.jpg", chaos="crash")]
POOLS = {"good": ("mixed-v1", GOOD), "poison": ("poison-v1", POISON), "chaos": ("chaos-v1", CHAOS)}


def test_burst_plan_cycles_the_corpus_deterministically() -> None:
    plan = loadgen.build_plan(loadgen.Shape("burst", count=12), POOLS, rng(15))
    again = loadgen.build_plan(loadgen.Shape("burst", count=12), POOLS, rng(15))

    assert len(plan) == 12 and plan == again
    assert Counter(p.file for p in plan).most_common(1)[0][1] <= 3
    assert {p.kind for p in plan} == {"good"}


def test_steady_plan_length_is_rate_times_duration() -> None:
    assert len(loadgen.build_plan(loadgen.Shape("steady", rate=5, duration=2.2), POOLS, rng(1))) == 11


def test_mix_plan_has_the_requested_composition() -> None:
    shape = loadgen.Shape("mix", count=100, poison=30, chaos=10, edge=2)
    plan = loadgen.build_plan(shape, POOLS, rng(1))

    kinds = Counter(p.kind for p in plan)
    assert kinds == {"good": 100, "poison": 30, "chaos": 10, "edge": 2}
    assert {p.file for p in plan if p.kind == "poison"} == {
        "bad1.jpg",
        "bad2.png",
    }  # edge files stay out of poison
    assert {p.chaos for p in plan if p.kind == "chaos"} == {"crash"}
    assert [p.kind for p in plan] != sorted(p.kind for p in plan)  # shuffled


def test_eicar_plan_carries_the_bytes_in_memory_only() -> None:
    plan = loadgen.build_plan(loadgen.Shape("eicar", count=2), {}, rng(1))

    assert len(plan) == 2
    assert plan[0].data == loadgen.eicar_bytes() and plan[0].expected == "MALWARE"


def test_empty_pool_is_a_clear_error() -> None:
    with pytest.raises(ValueError, match="make corpus"):
        loadgen.build_plan(loadgen.Shape("burst", count=3), {"good": ("mixed-v1", [])}, rng(1))


def test_unknown_shape_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown shape"):
        loadgen.build_plan(loadgen.Shape("zigzag"), POOLS, rng(1))


# --- uploads --------------------------------------------------------------------------------------


class FakeService:
    """API + S3 behind an httpx MockTransport; scripts decide what each call returns."""

    def __init__(self, api: list[int] | None = None, s3: list[int] | None = None, s3_body: str = "") -> None:
        self.api_script, self.s3_script, self.s3_body = list(api or []), list(s3 or []), s3_body
        self.api_requests: list[dict[str, Any]] = []
        self.s3_requests: list[httpx.Request] = []
        self.counter = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        if str(request.url) == API:
            self.api_requests.append(json.loads(request.content))
            status = self.api_script.pop(0) if self.api_script else 201
            if status != 201:
                return httpx.Response(
                    status,
                    json={"error": {"code": "BAD", "message": "x"}},
                    headers={"retry-after": "1"} if status == 429 else {},
                )
            self.counter += 1
            return httpx.Response(
                201,
                json={
                    "image_id": f"id-{self.counter}",
                    "upload": {
                        "url": S3_URL,
                        "fields": {
                            "key": f"uploads/id-{self.counter}/original.jpg",
                            "policy": "p",
                            "x-amz-signature": "s",
                        },
                    },
                },
            )
        self.s3_requests.append(request)
        status = self.s3_script.pop(0) if self.s3_script else 204
        return httpx.Response(status, text=self.s3_body if status >= 400 else "")


def uploader(service: FakeService, client: httpx.AsyncClient, **options: Any) -> loadgen.Uploader:
    async def fetch(item: loadgen.Planned) -> bytes:
        return b"x" * item.size

    opts = loadgen.Options(API, "e2-burst-01", **options)
    return loadgen.Uploader(client, opts, fetch, sleep=no_sleep, rng=rng(0))


def run_one(service: FakeService, item: loadgen.Planned, **options: Any) -> dict[str, Any]:
    async def go() -> dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(service.handler)) as client:
            return await uploader(service, client, **options).upload(item)

    return asyncio.run(go())


GOOD_ITEM = loadgen.Planned("a.jpg", "image/jpeg", "good", "DONE", 64)


def test_successful_upload_posts_the_signed_fields_with_the_file_last() -> None:
    service = FakeService()
    record = run_one(service, GOOD_ITEM)

    assert record["outcome"] == "accepted" and record["image_id"] == "id-1"
    assert record["http"] == {"api": [201], "s3": [204]}
    assert record["accepted_at"] >= record["started_at"] and record["upload_ms"] is not None
    assert service.api_requests == [
        {"filename": "a.jpg", "content_type": "image/jpeg", "size_bytes": 64, "run_id": "e2-burst-01"}
    ]
    body = service.s3_requests[0].content.decode("latin-1")
    names = re.findall(r'; name="([^"]+)"', body)
    assert names[-1] == "file" and names[:3] == ["key", "policy", "x-amz-signature"]


def test_throttled_api_is_retried_and_counted() -> None:
    service = FakeService(api=[429, 503])
    record = run_one(service, GOOD_ITEM)

    assert record["outcome"] == "accepted"
    assert record["http"]["api"] == [429, 503, 201]


def test_api_that_never_recovers_ends_as_error_after_the_retry_budget() -> None:
    service = FakeService(api=[500] * 10)
    record = run_one(service, GOOD_ITEM, retries=2)

    assert record["outcome"] == "error" and record["image_id"] is None
    assert record["http"]["api"] == [500, 500, 500]
    assert "500" in record["error"]


def test_api_400_is_an_edge_rejection_without_retries() -> None:
    service = FakeService(api=[400])
    record = run_one(service, loadgen.Planned("empty.jpg", "image/jpeg", "edge", "EDGE_REJECT", 0))

    assert record["outcome"] == "rejected_edge"
    assert record["http"]["api"] == [400] and record["error"] == "api: 400 BAD"


def test_s3_policy_refusal_is_an_edge_rejection_that_keeps_the_image_id() -> None:
    service = FakeService(s3=[403], s3_body="<Error><Code>EntityTooLarge</Code></Error>")
    record = run_one(service, GOOD_ITEM)

    assert record["outcome"] == "rejected_edge" and record["image_id"] == "id-1"
    assert record["error"] == "s3: 403 EntityTooLarge"


def test_s3_5xx_is_retried() -> None:
    service = FakeService(s3=[503, 204])
    record = run_one(service, GOOD_ITEM)

    assert record["outcome"] == "accepted" and record["http"]["s3"] == [503, 204]


def test_lie_size_declares_a_valid_size_for_edge_files() -> None:
    service = FakeService()
    run_one(
        service, loadgen.Planned("empty.jpg", "image/jpeg", "edge", "EDGE_REJECT", 0, data=b""), lie_size=True
    )
    run_one(
        service,
        loadgen.Planned(
            "big.jpg", "image/jpeg", "edge", "EDGE_REJECT", 0, data=b"x" * (loadgen.MAX_BYTES + 5)
        ),
        lie_size=True,
    )

    assert [r["size_bytes"] for r in service.api_requests] == [1, loadgen.MAX_BYTES]


def test_chaos_items_ask_for_chaos() -> None:
    service = FakeService()
    run_one(service, loadgen.Planned("c.jpg", "image/jpeg", "chaos", "DONE", 8, chaos="crash"))

    assert service.api_requests[0]["chaos"] == "crash"


def test_connection_errors_are_retried_as_code_zero() -> None:
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("boom")
        return FakeService().handler(request)

    async def go() -> dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(flaky)) as client:
            return await uploader(FakeService(), client).upload(GOOD_ITEM)

    record = asyncio.run(go())
    assert record["outcome"] == "accepted" and record["http"]["api"][0] == 0


def test_eicar_upload_never_touches_the_fetcher() -> None:
    service = FakeService()
    plan = loadgen.build_plan(loadgen.Shape("eicar"), {}, rng(1))

    async def go() -> dict[str, Any]:
        async def fetch(_: loadgen.Planned) -> bytes:
            raise AssertionError("eicar must stay in memory")

        async with httpx.AsyncClient(transport=httpx.MockTransport(service.handler)) as client:
            up = loadgen.Uploader(client, loadgen.Options(API, "e9-gate-01"), fetch, sleep=no_sleep)
            return await up.upload(plan[0])

    record = asyncio.run(go())
    assert record["outcome"] == "accepted" and record["bytes"] == 68
    assert loadgen.eicar_bytes() in service.s3_requests[0].content


# --- execute and summarize ------------------------------------------------------------------------


def test_execute_runs_everything_once_and_logs_each_line(tmp_path: Path) -> None:
    service = FakeService(api=[201, 429, 201, 201])
    plan = [loadgen.Planned(f"{i}.jpg", "image/jpeg", "good", "DONE", 8) for i in range(10)]
    lines: list[str] = []

    async def go() -> list[dict[str, Any]]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(service.handler)) as client:
            return await loadgen.execute(
                plan,
                uploader(service, client),
                loadgen.Pacing(concurrency=4),
                lambda r: lines.append(json.dumps(r)),
            )

    records = asyncio.run(go())

    assert len(records) == 10 == len(lines)
    assert {r["outcome"] for r in records} == {"accepted"}
    assert len({r["image_id"] for r in records}) == 10
    assert sorted(r["file"] for r in records) == sorted(p.file for p in plan)


def test_summarize_reports_outcomes_codes_and_rate() -> None:
    def rec(
        outcome: str, api: list[int], s3: list[int], upload_ms: int | None, kind: str = "good"
    ) -> dict[str, Any]:
        return {"outcome": outcome, "http": {"api": api, "s3": s3}, "upload_ms": upload_ms, "kind": kind}

    summary = loadgen.summarize(
        [
            rec("accepted", [201], [204], 100),
            rec("accepted", [429, 201], [204], 300),
            rec("rejected_edge", [400], [], None, "edge"),
        ],
        elapsed_s=2.0,
    )

    assert summary["outcomes"] == {"accepted": 2, "rejected_edge": 1}
    assert summary["http"] == {"api:201": 2, "api:400": 1, "api:429": 1, "s3:204": 2}
    assert summary["retried"] == 1 and summary["accepted_per_s"] == 1.0
    assert summary["upload_ms"] == {"p50": 200, "p95": 290}


def test_merge_phase_keeps_the_first_phase_params_and_appends() -> None:
    first = loadgen.merge_phase(None, "e3-modes-01", {"shape": "burst", "params": {"count": 3000}})
    both = loadgen.merge_phase(first, "e3-modes-01", {"shape": "steady", "params": {"rate": 5}})

    assert both["params"] == {"count": 3000}
    assert [p["shape"] for p in both["phases"]] == ["burst", "steady"]


# --- command line ---------------------------------------------------------------------------------


def test_remote_command_drops_laptop_only_flags() -> None:
    argv = [
        "burst",
        "--env",
        "dev",
        "--run-id",
        "e2-burst-01",
        "--count",
        "5000",
        "--remote",
        "--out=/tmp/x",
        "--concurrency",
        "64",
    ]
    assert loadgen.remote_command(argv) == [
        "burst",
        "--run-id",
        "e2-burst-01",
        "--count",
        "5000",
        "--concurrency",
        "64",
    ]


def test_parse_args_validates_the_run_id_and_shapes() -> None:
    args = loadgen.parse_args(
        ["mix", "--run-id", "e5-poison-01", "--count", "1000", "--poison", "30", "--chaos", "10"]
    )
    shape = loadgen.shape_of(args)
    assert shape == loadgen.Shape("mix", count=1000, poison=30, chaos=10)
    with pytest.raises(ValueError, match="must match"):
        loadgen.parse_args(["burst", "--run-id", "Bad Run", "--count", "1"])
    with pytest.raises(SystemExit):
        loadgen.parse_args(["steady", "--run-id", "e1-baseline-01", "--rate", "1"])


def test_resolve_runtime_prefers_flags_then_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UC15_API_BASE", "https://env.example/api/")
    monkeypatch.setenv("UC15_RUNS_BUCKET", "env-bucket")
    args = loadgen.parse_args(["burst", "--run-id", "e2-burst-01", "--count", "1"])
    assert loadgen.resolve_runtime(args) == ("https://env.example/api", "env-bucket")
    flagged = loadgen.parse_args(
        [
            "burst",
            "--run-id",
            "e2-burst-01",
            "--count",
            "1",
            "--api-base",
            "https://flag/api",
            "--runs-bucket",
            "b",
        ]
    )
    assert loadgen.resolve_runtime(flagged) == ("https://flag/api", "b")


def test_byte_cache_evicts_oldest_and_skips_huge_values() -> None:
    cache = loadgen.ByteCache(budget=100)
    cache.put(("s", "a"), b"x" * 20)
    cache.put(("s", "b"), b"x" * 20)
    cache.put(("s", "c"), b"x" * 20)
    cache.put(("s", "d"), b"x" * 20)
    cache.put(("s", "e"), b"x" * 20)
    cache.put(("s", "f"), b"x" * 20)  # 120 > budget: evicts "a"
    cache.put(("s", "huge"), b"x" * 90)  # larger than budget/4: not cached
    assert cache.get(("s", "a")) is None and cache.get(("s", "f")) is not None
    assert cache.get(("s", "huge")) is None


# --- the whole tool (local corpus, mocked API, moto S3) ---------------------------------------------


def test_amain_runs_phases_appends_the_client_log_and_uploads_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for k, v in {
        "AWS_ACCESS_KEY_ID": "t",
        "AWS_SECRET_ACCESS_KEY": "t",
        "AWS_DEFAULT_REGION": "ap-south-1",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("UC15_RUNS_DIR", str(tmp_path / "runs"))
    service = FakeService()
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        loadgen.httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(service.handler), **kw),
    )
    chaos = corpus.build_chaos(tmp_path / "corpus" / "chaos-v1", count=3)
    (tmp_path / "corpus" / "chaos-v1" / "manifest.csv").write_text(write_manifest(chaos))
    poison_dir = tmp_path / "corpus" / "poison-v1"
    poison = [e for e in corpus.build_poison(poison_dir) if e.expected_outcome == "REJECTED"]
    (poison_dir / "manifest.csv").write_text(write_manifest(poison))
    base = ["--run-id", "e3-modes-01", "--api-base", "https://cdn.example/api", "--runs-bucket", "runs"]
    base += ["--corpus-dir", str(tmp_path / "corpus"), "--corpus", "chaos-v1", "--jitter-s", "0"]

    with mock_aws():
        s3 = boto3.client("s3", region_name="ap-south-1")
        s3.create_bucket(Bucket="runs", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        first = loadgen.parse_args(["mix", *base, "--count", "4", "--poison", "2", "--chaos", "3"])
        assert asyncio.run(loadgen.amain(first, "https://cdn.example/api", "runs")) == 0
        second = loadgen.parse_args(["steady", *base, "--rate", "50", "--duration", "0.1"])
        assert asyncio.run(loadgen.amain(second, "https://cdn.example/api", "runs")) == 0
        local = (tmp_path / "runs" / "e3-modes-01" / "client.jsonl").read_text().splitlines()
        remote = (
            s3.get_object(Bucket="runs", Key="runs/e3-modes-01/client.jsonl")["Body"]
            .read()
            .decode()
            .splitlines()
        )
        meta = json.loads(s3.get_object(Bucket="runs", Key="runs/e3-modes-01/loadgen.json")["Body"].read())

    records = [json.loads(line) for line in local]
    assert (
        local == remote and len(records) == (4 + 2 + 3) + 5
    )  # mix: 4 good + 2 poison + 3 chaos; steady: ceil(5)
    assert {r["outcome"] for r in records} == {"accepted"}
    assert Counter(r["kind"] for r in records) == {"good": 4 + 5, "poison": 2, "chaos": 3}
    # the good pool here is chaos-v1 itself, so every non-poison request carries the chaos marker
    assert sum(1 for r in service.api_requests if r.get("chaos") == "crash") == 4 + 5 + 3
    assert sum(1 for r in service.api_requests if "chaos" not in r) == 2
    assert meta["params"]["shape"] == "mix" and [p["shape"] for p in meta["phases"]] == ["mix", "steady"]


def test_loadgen_imports_without_the_uc15_module() -> None:
    """The container image ships loadgen.py and runlib.py only; uc15.py (terraform lookup) must stay lazy."""
    import subprocess
    import sys
    from pathlib import Path

    tools = Path(__file__).resolve().parents[1]
    code = "import sys; sys.modules['uc15'] = None; import loadgen, runlib"
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=tools, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
