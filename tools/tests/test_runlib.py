from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal

import boto3
import pytest
from hypothesis import given
from hypothesis import strategies as st
from moto import mock_aws
from proof_helpers import ENV_VARS, REGION, build_stack, ledger_item

import runlib


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for k, v in ENV_VARS.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        yield


def test_percentile_matches_known_values() -> None:
    values = [10, 20, 30, 40, 50]
    assert runlib.percentile(values, 0) == 10
    assert runlib.percentile(values, 50) == 30
    assert runlib.percentile(values, 100) == 50
    assert runlib.percentile(values, 95) == pytest.approx(48.0)
    assert runlib.percentile([7], 99) == 7
    assert runlib.percentile([], 50) is None


@given(st.lists(st.floats(0, 1e6, allow_nan=False), min_size=1, max_size=200), st.floats(0, 100))
def test_percentile_stays_within_the_data_and_is_monotonic(values: list[float], q: float) -> None:
    p = runlib.percentile(values, q)
    assert p is not None
    assert min(values) <= p <= max(values)
    higher = runlib.percentile(values, min(100.0, q + 1))
    assert higher is not None
    assert higher >= p - 1e-6


def test_percentile_rejects_out_of_range_q() -> None:
    with pytest.raises(ValueError, match=r"0\.\.100"):
        runlib.percentile([1], 101)


def test_latency_stats_rounds_and_handles_empty() -> None:
    assert runlib.latency_stats([100.04, 200.0]) == {"p50": 150.0, "p95": 195.0, "p99": 199.0}
    assert runlib.latency_stats([]) == {"p50": None, "p95": None, "p99": None}


@pytest.mark.parametrize("run_id", ["e2-burst-01", "adhoc", "abc"])
def test_valid_run_ids(run_id: str) -> None:
    assert runlib.validate_run_id(run_id) == run_id


@pytest.mark.parametrize("run_id", ["ab", "E2-burst", "has space", "x" * 41, "a/b", ""])
def test_invalid_run_ids(run_id: str) -> None:
    with pytest.raises(ValueError, match="must match"):
        runlib.validate_run_id(run_id)


def test_iso_round_trip() -> None:
    ms = 1_765_700_000_123
    assert runlib.iso_to_ms(runlib.ms_to_iso(ms)) == ms
    assert runlib.ms_to_iso(ms).endswith(".123Z")


def test_client_log_counts_outcomes_and_survives_garbage() -> None:
    lines = [
        '{"image_id":"a","outcome":"accepted"}',
        "",
        "not json",
        '{"image_id":"b","outcome":"rejected_edge"}',
        "[1,2]",
        '{"image_id":null,"outcome":"error"}',
        '{"image_id":"c","outcome":"accepted"}',
    ]
    log = runlib.parse_client_log(lines)
    assert log.accepted_ids == ["a", "c"]
    assert log.count("rejected_edge") == 1
    assert log.count("error") == 1
    assert log.malformed == 2


def test_manifest_round_trip() -> None:
    entries = [
        runlib.CorpusEntry("a.jpg", "jpeg", "image/jpeg", 100, 50, 0.005, 1234, True, 6, "DONE"),
        runlib.CorpusEntry(
            "x.png", "png", "image/png", 20000, 20000, 400.0, 400000, False, 1, "REJECTED", "TOO_MANY_PIXELS"
        ),
        runlib.CorpusEntry(
            "c.jpg", "jpeg", "image/jpeg", 800, 600, 0.48, 999, False, 1, "DONE", chaos="crash"
        ),
    ]
    assert runlib.read_manifest(runlib.write_manifest(entries)) == [
        runlib.CorpusEntry(**{**e.__dict__, "mp": round(e.mp, 3)}) for e in entries
    ]


def test_plain_converts_decimals_recursively() -> None:
    assert runlib.plain({"a": Decimal("3"), "b": [Decimal("1.5")], "c": {"d": Decimal("0")}}) == {
        "a": 3,
        "b": [1.5],
        "c": {"d": 0},
    }


def test_targets_from_stack_output(aws: None) -> None:
    targets = build_stack()
    assert targets.prefix == "uc15-dev"
    assert targets.services == {"live": "uc15-dev-worker-live", "backfill": "uc15-dev-worker-backfill"}
    assert targets.resource_id("live") == "service/uc15-dev/uc15-dev-worker-live"
    assert targets.max_tasks == {"live": 10, "backfill": 2}
    assert targets.runs_bucket == "uc15-dev-runs"
    assert targets.site_url == "https://d111.cloudfront.net"
    assert runlib.queue_name(targets.queue_urls["live"]) == "uc15-dev-live"


def test_fetch_ledger_pages_through_the_by_run_index(aws: None) -> None:
    build_stack()
    table = boto3.resource("dynamodb", region_name=REGION).Table("uc15-dev-images")
    for i in range(30):
        table.put_item(Item=ledger_item(f"id-{i:02d}", "e2-burst-01", "DONE", end_to_end_ms=i))
    table.put_item(Item=ledger_item("other", "other-run", "DONE"))

    items = runlib.fetch_ledger(table, "e2-burst-01", ["image_id", "status", "end_to_end_ms"])

    assert len(items) == 30
    assert {i["status"] for i in items} == {"DONE"}
    assert sorted(i["end_to_end_ms"] for i in items) == list(range(30))
    assert "run_id" not in items[0]  # projection honoured


def test_load_client_log_prefers_local_then_bucket(
    aws: None, tmp_path: runlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    targets = build_stack()
    monkeypatch.setenv("UC15_RUNS_DIR", str(tmp_path))
    s3 = boto3.client("s3", region_name=REGION)
    s3.put_object(
        Bucket=targets.runs_bucket,
        Key="runs/e2-burst-01/client.jsonl",
        Body=b'{"image_id":"remote","outcome":"accepted"}\n',
    )

    assert runlib.load_client_log("e2-burst-01", s3, targets.runs_bucket) is not None
    remote = runlib.load_client_log("e2-burst-01", s3, targets.runs_bucket)
    assert remote is not None and remote.accepted_ids == ["remote"]

    (tmp_path / "e2-burst-01").mkdir()
    (tmp_path / "e2-burst-01" / "client.jsonl").write_text('{"image_id":"local","outcome":"accepted"}\n')
    local = runlib.load_client_log("e2-burst-01", s3, targets.runs_bucket)
    assert local is not None and local.accepted_ids == ["local"]
    assert runlib.load_client_log("missing-run", s3, targets.runs_bucket) is None
