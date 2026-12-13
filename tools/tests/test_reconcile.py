from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import quote_plus

import boto3
import pytest
from hypothesis import given
from hypothesis import strategies as st
from moto import mock_aws
from proof_helpers import ENV_VARS, REGION, build_stack, done_item, ledger_item

import reconcile
from runlib import Targets

RUN = "e2-burst-01"
IDS = [f"0193aaaa-0000-7000-8000-{i:012d}" for i in range(30)]


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    for k, v in ENV_VARS.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("UC15_RUNS_DIR", str(tmp_path))
    monkeypatch.setattr(reconcile, "DLQ_POLL_WAIT_S", 0)
    with mock_aws():
        yield


def s3_event(image_id: str, ext: str = "jpg") -> str:
    key = f"uploads/{image_id}/original.{ext}"
    return json.dumps(
        {
            "Records": [
                {"eventSource": "aws:s3", "s3": {"bucket": {"name": "b"}, "object": {"key": quote_plus(key)}}}
            ]
        }
    )


# --- arithmetic -----------------------------------------------------------------------------------


def test_lost_formula_is_the_briefs_formula() -> None:
    assert reconcile.lost_count(5000, 4990, 8, 2, 0) == 0
    assert reconcile.lost_count(5000, 4990, 8, 1, 0) == 1
    assert reconcile.lost_count(100, 99, 0, 0, 0) == 1
    assert reconcile.lost_count(10, 8, 1, 1, 1) == -1  # double counting would show as negative


def test_classify_puts_every_accepted_image_in_exactly_one_bucket() -> None:
    status = {
        IDS[0]: "DONE",
        IDS[1]: "DONE",
        IDS[2]: "REJECTED",
        IDS[3]: "FAILED",
        IDS[4]: "PROCESSING",
        IDS[5]: "PROCESSING",
        IDS[6]: "AWAITING_UPLOAD",
    }
    dlq = {IDS[5], IDS[3], IDS[0]}  # a DLQ copy never overrides a terminal status

    result = reconcile.classify(IDS[:9], status, dlq)

    assert (result.done, result.rejected, result.failed) == (IDS[:2], [IDS[2]], [IDS[3]])
    assert result.in_dlq == [IDS[5]]
    assert result.lost == {
        IDS[4]: "stuck_processing",
        IDS[6]: "stuck_awaiting_upload",
        IDS[7]: "missing_from_ledger",
        IDS[8]: "missing_from_ledger",
    }
    assert result.lost_by_reason == {
        "stuck_processing": 1,
        "stuck_awaiting_upload": 1,
        "missing_from_ledger": 2,
    }
    n = len(result.done) + len(result.rejected) + len(result.failed) + len(result.in_dlq)
    assert (
        reconcile.lost_count(
            9, len(result.done), len(result.rejected), len(result.in_dlq), len(result.failed)
        )
        == len(result.lost)
        == 9 - n
    )


@given(
    st.lists(st.sampled_from(["DONE", "REJECTED", "FAILED", "PROCESSING", None]), min_size=0, max_size=40),
    st.sets(st.integers(0, 39)),
)
def test_classification_arithmetic_always_balances(
    statuses: list[str | None], dlq_positions: set[int]
) -> None:
    ids = [f"id-{i}" for i in range(len(statuses))]
    status_by_id = {i: s for i, s in zip(ids, statuses, strict=True) if s}
    result = reconcile.classify(ids, status_by_id, {f"id-{p}" for p in dlq_positions})
    counted = len(result.done) + len(result.rejected) + len(result.failed) + len(result.in_dlq)
    assert counted + len(result.lost) == len(ids)
    assert reconcile.lost_count(
        len(ids), len(result.done), len(result.rejected), len(result.in_dlq), len(result.failed)
    ) == len(result.lost)


# --- parsing queue bodies -------------------------------------------------------------------------


def test_image_ids_from_each_message_shape() -> None:
    guardduty = json.dumps({"detail": {"s3ObjectDetails": {"objectKey": f"uploads/{IDS[1]}/original.png"}}})
    backfill = json.dumps(
        {"type": "backfill", "bucket": "b", "key": f"uploads/{IDS[2]}/original.webp", "spec_version": 2}
    )
    multi = json.dumps(
        {
            "Records": [
                {"s3": {"object": {"key": f"uploads/{IDS[3]}/original.jpg"}}},
                {"s3": {"object": {"key": f"uploads/{IDS[4]}/original.jpg"}}},
            ]
        }
    )

    assert reconcile.image_ids_from_body(s3_event(IDS[0])) == [IDS[0]]
    assert reconcile.image_ids_from_body(guardduty) == [IDS[1]]
    assert reconcile.image_ids_from_body(backfill) == [IDS[2]]
    assert reconcile.image_ids_from_body(multi) == [IDS[3], IDS[4]]
    assert reconcile.image_ids_from_body('{"Service":"Amazon S3","Event":"s3:TestEvent"}') == []
    assert reconcile.image_ids_from_body("not json") == []
    assert reconcile.image_ids_from_body(f"plain text mentioning uploads/{IDS[5]}/original.jpg") == [IDS[5]]


@given(st.uuids(version=4), st.sampled_from(["jpg", "png", "webp"]))
def test_url_encoded_keys_still_yield_the_image_id(image_id: object, ext: str) -> None:
    assert reconcile.image_ids_from_body(s3_event(str(image_id), ext)) == [str(image_id)]


def test_expected_outputs_per_spec_version() -> None:
    assert reconcile.expected_outputs(1) == ["sm.webp", "sm.jpg", "md.webp", "md.jpg", "lg.webp", "lg.jpg"]
    assert (
        reconcile.expected_outputs(2)[-2:] == ["xl.webp", "xl.jpg"]
        and len(reconcile.expected_outputs(2)) == 8
    )


# --- DLQ peek -------------------------------------------------------------------------------------


def test_peek_reads_every_dlq_message_and_leaves_them_all_there(aws: None) -> None:
    targets = build_stack()
    sqs = boto3.client("sqs", region_name=REGION)
    url = targets.dlq_urls["live"]
    for image_id in IDS[:25]:
        sqs.send_message(QueueUrl=url, MessageBody=s3_event(image_id))

    peeked = reconcile.peek_dlq(sqs, url, visibility_s=30)

    assert sorted(i for m in peeked for i in m["ids"]) == sorted(IDS[:25])
    attrs = sqs.get_queue_attributes(
        QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
    )["Attributes"]
    assert (attrs["ApproximateNumberOfMessages"], attrs["ApproximateNumberOfMessagesNotVisible"]) == (
        "25",
        "0",
    )  # released, not deleted


def test_peek_of_an_empty_dlq(aws: None) -> None:
    targets = build_stack()
    assert reconcile.peek_dlq(boto3.client("sqs", region_name=REGION), targets.dlq_urls["live"]) == []


# --- outputs --------------------------------------------------------------------------------------


def test_plan_output_checks_flags_missing_variants_and_wrong_keys() -> None:
    good, short, wrong = done_item(IDS[0], RUN), done_item(IDS[1], RUN), done_item(IDS[2], RUN)
    del short["outputs"]["lg.webp"]
    wrong["outputs"]["md.jpg"]["key"] = "t/elsewhere/md.jpg"
    v2_missing_xl = done_item(IDS[3], RUN, spec=2)
    for name in ("xl.webp", "xl.jpg"):
        del v2_missing_xl["outputs"][name]

    checks, problems = reconcile.plan_output_checks([good, short, wrong, v2_missing_xl])

    assert {(p["image_id"], p["problem"], p["output"]) for p in problems} == {
        (IDS[1], "missing_variant", "lg.webp"),
        (IDS[2], "key_mismatch", "md.jpg"),
        (IDS[3], "missing_variant", "xl.webp"),
        (IDS[3], "missing_variant", "xl.jpg"),
    }
    assert len([c for c in checks if c.image_id == IDS[0]]) == 6


def test_verify_outputs_finds_missing_objects_and_size_mismatches(aws: None) -> None:
    targets = build_stack()
    s3 = boto3.client("s3", region_name=REGION)
    item = done_item(IDS[0], RUN)
    for name, meta in item["outputs"].items():
        if name != "sm.jpg":  # sm.jpg never written
            s3.put_object(
                Bucket=targets.thumbnails_bucket,
                Key=meta["key"],
                Body=b"x" * (100 if name != "md.jpg" else 7),
            )
    checks, _ = reconcile.plan_output_checks([item])

    problems = reconcile.verify_outputs(s3, targets.thumbnails_bucket, checks, workers=4)

    by_output = {p["output"]: p for p in problems}
    assert set(by_output) == {"sm.jpg", "md.jpg"}
    assert by_output["sm.jpg"]["problem"] == "missing_object" and by_output["sm.jpg"]["error"] == "404"
    assert by_output["md.jpg"] == {
        "image_id": IDS[0],
        "problem": "size_mismatch",
        "output": "md.jpg",
        "expected": 100,
        "actual": 7,
    }


# --- the whole check ------------------------------------------------------------------------------


def seed_run(targets: Targets, *, drop: str | None = None, extra_in_dlq: bool = True) -> None:
    """10 accepted: 6 DONE (outputs in S3), 2 REJECTED, 1 FAILED, 1 PROCESSING with its message in the DLQ."""
    s3 = boto3.client("s3", region_name=REGION)
    table = boto3.resource("dynamodb", region_name=REGION).Table("uc15-dev-images")
    sqs = boto3.client("sqs", region_name=REGION)
    for image_id in IDS[:6]:
        item = done_item(image_id, RUN)
        table.put_item(Item=item)
        for meta in item["outputs"].values():
            s3.put_object(Bucket=targets.thumbnails_bucket, Key=meta["key"], Body=b"x" * 100)
    for image_id in IDS[6:8]:
        table.put_item(Item=ledger_item(image_id, RUN, "REJECTED", reason_code="CORRUPT"))
    table.put_item(Item=ledger_item(IDS[8], RUN, "FAILED"))
    if drop != IDS[9]:
        table.put_item(Item=ledger_item(IDS[9], RUN, "PROCESSING"))
        if extra_in_dlq:
            sqs.send_message(QueueUrl=targets.dlq_urls["live"], MessageBody=s3_event(IDS[9]))
    lines = [{"image_id": i, "outcome": "accepted"} for i in IDS[:10]] + [
        {"image_id": None, "outcome": "rejected_edge"}
    ]
    body = "".join(json.dumps(line) + "\n" for line in lines)
    s3.put_object(Bucket=targets.runs_bucket, Key=f"runs/{RUN}/client.jsonl", Body=body.encode())


def run_reconcile(targets: Targets, **kwargs: bool) -> dict[str, object] | None:
    aws = reconcile.Aws(
        boto3.client("sqs", region_name=REGION),
        boto3.client("s3", region_name=REGION),
        boto3.resource("dynamodb", region_name=REGION).Table("uc15-dev-images"),
    )
    return reconcile.reconcile(targets, aws, RUN, **kwargs)


def test_reconcile_passes_when_every_accepted_image_is_accounted_for(aws: None) -> None:
    targets = build_stack()
    seed_run(targets)

    result = run_reconcile(targets)

    assert result is not None
    assert result["verdict"] == "PASS" and result["lost"] == 0
    assert (result["accepted"], result["done"], result["rejected"], result["failed"], result["in_dlq"]) == (
        10,
        6,
        2,
        1,
        1,
    )
    assert result["client"] == {"records": 11, "rejected_at_edge": 1, "errors": 0, "malformed_lines": 0}
    assert result["outputs"] == {
        "images_checked": 6,
        "objects_checked": 36,
        "problem_count": 0,
        "problems": [],
    }
    assert result["dlq"]["live"]["image_ids"] == [IDS[9]]  # type: ignore[index]
    sqs = boto3.client("sqs", region_name=REGION)
    assert (
        sqs.get_queue_attributes(
            QueueUrl=targets.dlq_urls["live"], AttributeNames=["ApproximateNumberOfMessages"]
        )["Attributes"]["ApproximateNumberOfMessages"]
        == "1"
    )


def test_reconcile_fails_on_a_lost_image(aws: None) -> None:
    targets = build_stack()
    seed_run(targets, extra_in_dlq=False)  # PROCESSING and nowhere in the DLQ: lost

    result = run_reconcile(targets)

    assert result is not None
    assert result["verdict"] == "FAIL" and result["lost"] == 1
    assert result["lost_by_reason"] == {"stuck_processing": 1} and result["lost_ids"] == {
        IDS[9]: "stuck_processing"
    }


def test_reconcile_fails_on_an_image_missing_from_the_ledger(aws: None) -> None:
    targets = build_stack()
    seed_run(targets, drop=IDS[9])

    result = run_reconcile(targets)

    assert result is not None
    assert result["lost"] == 1 and result["lost_by_reason"] == {"missing_from_ledger": 1}


def test_reconcile_fails_when_a_done_image_lacks_an_output(aws: None) -> None:
    targets = build_stack()
    seed_run(targets)
    boto3.client("s3", region_name=REGION).delete_object(
        Bucket=targets.thumbnails_bucket, Key=f"t/{IDS[2]}/v1/lg.webp"
    )

    result = run_reconcile(targets)

    assert result is not None
    assert result["lost"] == 0 and result["verdict"] == "FAIL"
    assert result["outputs"]["problems"] == [
        {"image_id": IDS[2], "problem": "missing_object", "output": "lg.webp", "error": "404"}
    ]  # type: ignore[index]


def test_reconcile_refreshes_a_stale_index_with_consistent_reads(
    aws: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    targets = build_stack()
    seed_run(targets)
    real = reconcile.fetch_ledger
    monkeypatch.setattr(
        reconcile,
        "fetch_ledger",
        lambda table, run_id, attrs: [i for i in real(table, run_id, attrs) if i["image_id"] != IDS[0]],
    )

    result = run_reconcile(targets)

    assert result is not None and result["lost"] == 0 and result["done"] == 6


def test_without_a_client_log_reconcile_refuses_unless_told_to_trust_the_ledger(aws: None) -> None:
    targets = build_stack()
    seed_run(targets)
    boto3.client("s3", region_name=REGION).delete_object(
        Bucket=targets.runs_bucket, Key=f"runs/{RUN}/client.jsonl"
    )

    assert run_reconcile(targets) is None
    fallback = run_reconcile(targets, ledger_as_accepted=True)
    assert fallback is not None and fallback["accepted_source"] == "ledger" and fallback["accepted"] == 10


# --- redrive --------------------------------------------------------------------------------------


def test_mark_failed_only_touches_processing_images(aws: None) -> None:
    build_stack()
    table = boto3.resource("dynamodb", region_name=REGION).Table("uc15-dev-images")
    table.put_item(Item=ledger_item(IDS[0], RUN, "PROCESSING", version=2))
    table.put_item(Item=done_item(IDS[1], RUN))

    marked = reconcile.mark_failed(table, [IDS[0], IDS[1], "unknown-id"])

    assert marked == 1
    failed = table.get_item(Key={"image_id": IDS[0]})["Item"]
    assert failed["status"] == "FAILED" and failed["reason_code"] == "MAX_RECEIVES" and failed["version"] == 3
    assert table.get_item(Key={"image_id": IDS[1]})["Item"]["status"] == "DONE"
