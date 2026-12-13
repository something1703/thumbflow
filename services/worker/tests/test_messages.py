"""2.2 message parsing (02-contracts §4)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from urllib.parse import quote_plus

from hypothesis import given, settings
from hypothesis import strategies as st

from thumbnailer.ids import uuid7
from thumbnailer.messages import Job, TestEvent, Unknown, parse, with_delivery

IID = uuid7(1_765_600_000_000)


def ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso).replace(tzinfo=UTC).timestamp() * 1000)


KEY = f"uploads/{IID}/original.jpg"


def s3_record(key: str = KEY, name: str = "ObjectCreated:Put", **obj: object) -> dict[str, object]:
    return {
        "eventVersion": "2.1",
        "eventSource": "aws:s3",
        "eventName": name,
        "eventTime": "2026-12-14T10:00:00.123Z",
        "s3": {"bucket": {"name": "orig"}, "object": {"key": key, "size": 4096, "eTag": "e", "versionId": "v1", **obj}},
    }


def test_shape_a_single_record() -> None:
    jobs = parse(json.dumps({"Records": [s3_record()]}))
    assert isinstance(jobs, list) and len(jobs) == 1
    job = jobs[0]
    assert (job.image_id, job.bucket, job.key, job.version_id, job.size, job.source) == (
        IID,
        "orig",
        KEY,
        "v1",
        4096,
        "s3",
    )
    assert job.event_time_ms == ms("2026-12-14T10:00:00.123")
    assert job.key_conforms and job.scan_clean and job.spec_version == 1


def test_shape_a_multiple_records_and_encoded_key() -> None:
    other = uuid7()
    body = {"Records": [s3_record(), s3_record(key=quote_plus(f"uploads/{other}/original.png", safe="/"))]}
    jobs = parse(json.dumps(body), default_spec_version=2)
    assert isinstance(jobs, list)
    assert [j.image_id for j in jobs] == [IID, other]
    assert all(j.spec_version == 2 for j in jobs)


def test_shape_a_plus_decodes_to_space_and_falls_back_to_uuid5() -> None:
    jobs = parse(json.dumps({"Records": [s3_record(key="uploads/phase1-check/a+b%2Bc.jpg")]}))
    assert isinstance(jobs, list)
    assert jobs[0].key == "uploads/phase1-check/a b+c.jpg"
    assert not jobs[0].key_conforms


def test_shape_b_test_event() -> None:
    body = {"Service": "Amazon S3", "Event": "s3:TestEvent", "Time": "t", "Bucket": "orig"}
    assert parse(json.dumps(body)) == TestEvent(bucket="orig")


def test_shape_c_guardduty_clean_and_threat() -> None:
    def gd(status: str, result: str) -> str:
        return json.dumps(
            {
                "version": "0",
                "source": "aws.guardduty",
                "time": "2026-12-14T10:00:02Z",
                "detail-type": "GuardDuty Malware Protection Object Scan Result",
                "detail": {
                    "scanStatus": status,
                    "s3ObjectDetails": {"bucketName": "orig", "objectKey": KEY, "eTag": "e", "versionId": "v9"},
                    "scanResultDetails": {"scanResultStatus": result, "threats": None},
                },
            }
        )

    clean = parse(gd("COMPLETED", "NO_THREATS_FOUND"))
    bad = parse(gd("COMPLETED", "THREATS_FOUND"))
    skipped = parse(gd("SKIPPED", "UNSUPPORTED"))
    assert isinstance(clean, list) and clean[0].scan_clean and clean[0].source == "guardduty"
    assert clean[0].version_id == "v9" and clean[0].event_time_ms == ms("2026-12-14T10:00:02")
    assert isinstance(bad, list) and not bad[0].scan_clean and bad[0].scan_result == "THREATS_FOUND"
    assert isinstance(skipped, list) and not skipped[0].scan_clean


def test_shape_d_backfill() -> None:
    body = {
        "type": "backfill",
        "schema": 1,
        "bucket": "orig",
        "key": KEY,
        "version_id": "v3",
        "spec_version": 2,
        "job_id": "j",
        "task_id": "t",
    }
    jobs = parse(json.dumps(body))
    assert isinstance(jobs, list)
    assert (jobs[0].source, jobs[0].spec_version, jobs[0].version_id) == ("backfill", 2, "v3")


def test_backfill_bad_schema_or_spec() -> None:
    base = {"type": "backfill", "bucket": "orig", "key": KEY}
    assert isinstance(parse(json.dumps({**base, "schema": 2, "spec_version": 2})), Unknown)
    assert isinstance(parse(json.dumps({**base, "schema": 1, "spec_version": "2"})), Unknown)
    assert isinstance(parse(json.dumps({**base, "schema": 1, "spec_version": True})), Unknown)


def test_unknown_shapes() -> None:
    for body in [
        "not json",
        "[]",
        "null",
        '{"hello":1}',
        '{"Records":[]}',
        '{"Records":"x"}',
        json.dumps({"Records": [s3_record(name="ObjectRemoved:Delete")]}),
        json.dumps({"Records": [{"eventSource": "aws:sqs"}]}),
        json.dumps({"Records": [s3_record(key="")]}),
        json.dumps({"Records": [{"eventSource": "aws:s3", "eventName": "ObjectCreated:Put", "s3": "x"}]}),
        json.dumps({"source": "aws.guardduty", "detail": {}}),
    ]:
        assert isinstance(parse(body), Unknown), body


def test_with_delivery_attaches_sqs_fields() -> None:
    jobs = parse(json.dumps({"Records": [s3_record()]}))
    assert isinstance(jobs, list)
    job = with_delivery(jobs[0], lane="backfill", message_id="m", receipt_handle="r", receive_count=3, sent_ts_ms=5)
    assert isinstance(job, Job)
    assert (job.lane, job.message_id, job.receipt_handle, job.receive_count, job.sent_ts_ms) == (
        "backfill",
        "m",
        "r",
        3,
        5,
    )


KEY_CHARS = st.characters(min_codepoint=32, max_codepoint=0x2FFF, blacklist_categories=("Cs",))


@given(st.text(KEY_CHARS, min_size=1, max_size=120))
@settings(max_examples=300)
def test_property_any_key_round_trips_through_s3_encoding(raw: str) -> None:
    encoded = quote_plus(raw, safe="/")
    jobs = parse(json.dumps({"Records": [s3_record(key=encoded)]}))
    assert isinstance(jobs, list)
    assert jobs[0].key == raw


@given(
    st.recursive(
        st.none() | st.booleans() | st.integers() | st.text(max_size=20),
        lambda inner: (
            st.lists(inner, max_size=4)
            | st.dictionaries(
                st.sampled_from(
                    [
                        "Records",
                        "s3",
                        "object",
                        "key",
                        "bucket",
                        "name",
                        "eventSource",
                        "eventName",
                        "Event",
                        "source",
                        "detail",
                        "type",
                        "schema",
                        "x",
                    ]
                ),
                inner,
                max_size=5,
            )
        ),
        max_leaves=25,
    )
)
@settings(max_examples=400)
def test_property_parser_never_raises(doc: object) -> None:
    result = parse(json.dumps(doc))
    assert isinstance(result, list | TestEvent | Unknown)


@given(st.binary(max_size=200))
def test_property_garbage_bytes_never_raise(data: bytes) -> None:
    assert isinstance(parse(data.decode("latin-1")), list | TestEvent | Unknown)


# ---------------------------------------------------------------- shape C (GuardDuty scan result), gate on

SCAN_STATUSES = ["COMPLETED", "SKIPPED", "FAILED"]
SCAN_RESULTS = ["NO_THREATS_FOUND", "THREATS_FOUND", "UNSUPPORTED", "ACCESS_DENIED", "FAILED"]


def gd_body(status: object, result: object, key: str = KEY, when: object = "2026-12-14T10:00:02Z") -> str:
    return json.dumps(
        {
            "version": "0",
            "id": "evt",
            "detail-type": "GuardDuty Malware Protection Object Scan Result",
            "source": "aws.guardduty",
            "time": when,
            "detail": {
                "schemaVersion": "1.0",
                "scanStatus": status,
                "resourceType": "S3_OBJECT",
                "s3ObjectDetails": {"bucketName": "orig", "objectKey": key, "eTag": "e", "versionId": "v9"},
                "scanResultDetails": {"scanResultStatus": result, "threats": None},
            },
        }
    )


def test_shape_c_every_documented_combination_only_one_is_clean() -> None:
    clean = []
    for status in SCAN_STATUSES:
        for result in SCAN_RESULTS:
            jobs = parse(gd_body(status, result))
            assert isinstance(jobs, list) and len(jobs) == 1
            job = jobs[0]
            assert (job.scan_status, job.scan_result, job.source) == (status, result, "guardduty")
            assert job.image_id == IID and job.key == KEY and job.version_id == "v9"
            assert job.event_time_ms == ms("2026-12-14T10:00:02")
            if job.scan_clean:
                clean.append((status, result))
    assert clean == [("COMPLETED", "NO_THREATS_FOUND")]


def test_shape_c_missing_or_odd_scan_fields_are_never_clean() -> None:
    for status, result in [(None, "NO_THREATS_FOUND"), ("COMPLETED", None), (None, None), ("", ""), (1, 2), ("x", "y")]:
        jobs = parse(gd_body(status, result))
        assert isinstance(jobs, list) and not jobs[0].scan_clean, (status, result)
    no_details = json.dumps(
        {
            "source": "aws.guardduty",
            "time": "2026-12-14T10:00:02Z",
            "detail": {"scanStatus": "COMPLETED", "s3ObjectDetails": {"bucketName": "orig", "objectKey": KEY}},
        }
    )
    parsed = parse(no_details)
    assert isinstance(parsed, list) and not parsed[0].scan_clean  # COMPLETED without a result is not a clearance


def test_shape_c_without_time_has_no_event_time_and_bad_time_is_ignored() -> None:
    for when in (None, "", "not a time", 5):
        jobs = parse(gd_body("COMPLETED", "NO_THREATS_FOUND", when=when))
        assert isinstance(jobs, list) and jobs[0].event_time_ms is None


def test_shape_c_key_is_decoded_defensively_and_checked_against_the_pattern() -> None:
    encoded = parse(gd_body("COMPLETED", "NO_THREATS_FOUND", key=quote_plus(KEY, safe="/")))
    assert isinstance(encoded, list) and encoded[0].key == KEY and encoded[0].key_conforms
    odd = parse(gd_body("COMPLETED", "NO_THREATS_FOUND", key="uploads/some%20name.jpg"))
    assert isinstance(odd, list) and not odd[0].key_conforms


def test_shape_c_without_bucket_or_key_is_unknown() -> None:
    for detail in [
        {},
        {"s3ObjectDetails": {"bucketName": "orig"}},
        {"s3ObjectDetails": {"objectKey": KEY}},
        {"s3ObjectDetails": []},
        {"s3ObjectDetails": {"bucketName": 1, "objectKey": KEY}},
    ]:
        assert isinstance(parse(json.dumps({"source": "aws.guardduty", "detail": detail})), Unknown), detail


@given(
    status=st.one_of(st.sampled_from(SCAN_STATUSES), st.text(max_size=12), st.none()),
    result=st.one_of(st.sampled_from(SCAN_RESULTS), st.text(max_size=12), st.none()),
)
@settings(max_examples=300)
def test_property_shape_c_clean_iff_completed_and_no_threats(status: str | None, result: str | None) -> None:
    jobs = parse(gd_body(status, result))
    assert isinstance(jobs, list)
    assert jobs[0].scan_clean == ((status, result) == ("COMPLETED", "NO_THREATS_FOUND"))


@given(st.text(KEY_CHARS, min_size=1, max_size=120))
@settings(max_examples=200)
def test_property_shape_c_key_round_trips_through_encoding(raw: str) -> None:
    jobs = parse(gd_body("COMPLETED", "NO_THREATS_FOUND", key=quote_plus(raw, safe="/")))
    assert isinstance(jobs, list) and jobs[0].key == raw


@given(
    st.dictionaries(
        st.sampled_from(["detail", "source", "time", "scanStatus", "s3ObjectDetails", "scanResultDetails", "x"]),
        st.recursive(
            st.none() | st.booleans() | st.integers() | st.text(max_size=8),
            lambda inner: (
                st.lists(inner, max_size=3)
                | st.dictionaries(
                    st.sampled_from(["scanStatus", "s3ObjectDetails", "scanResultDetails", "bucketName", "objectKey"]),
                    inner,
                    max_size=4,
                )
            ),
            max_leaves=15,
        ),
        max_size=6,
    )
)
@settings(max_examples=300)
def test_property_shape_c_malformed_never_raises_and_unknown_is_never_clean(doc: dict[str, object]) -> None:
    result = parse(json.dumps({**doc, "source": "aws.guardduty"}))
    assert isinstance(result, list | TestEvent | Unknown)
    if isinstance(result, list):
        assert all(j.source == "guardduty" for j in result)
