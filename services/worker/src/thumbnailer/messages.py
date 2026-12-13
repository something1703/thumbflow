"""Parse SQS message bodies into Jobs (02-contracts §4, shapes A-D).

The parser never raises: anything it does not understand becomes `Unknown`, which the runner logs,
counts as Outcome=Error and leaves on the queue so it reaches the DLQ (never silently deleted).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal
from urllib.parse import unquote_plus

from thumbnailer.ids import image_id_for

Source = Literal["s3", "guardduty", "backfill"]
CLEAN = ("COMPLETED", "NO_THREATS_FOUND")


@dataclass(frozen=True)
class Job:
    image_id: str
    bucket: str
    key: str
    version_id: str | None
    etag: str | None
    size: int | None
    source: Source
    event_time_ms: int | None
    spec_version: int
    key_conforms: bool
    scan_status: str | None = None  # guardduty: scanStatus
    scan_result: str | None = None  # guardduty: scanResultStatus
    lane: str = "live"
    message_id: str = ""
    receipt_handle: str = ""
    receive_count: int = 1
    sent_ts_ms: int | None = None

    @property
    def scan_clean(self) -> bool:
        return self.source != "guardduty" or (self.scan_status, self.scan_result) == CLEAN


@dataclass(frozen=True)
class TestEvent:
    __test__ = False  # not a pytest test class
    bucket: str | None


@dataclass(frozen=True)
class Unknown:
    reason: str


Parsed = list[Job] | TestEvent | Unknown


def _iso_ms(value: Any) -> int | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def _opt_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _opt_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _job(bucket: Any, raw_key: Any, *, source: Source, spec_version: int, **fields: Any) -> Job | None:
    if not isinstance(bucket, str) or not bucket or not isinstance(raw_key, str) or not raw_key:
        return None
    key = unquote_plus(raw_key)
    image_id, conforms = image_id_for(bucket, key)
    return Job(
        image_id=image_id,
        bucket=bucket,
        key=key,
        source=source,
        spec_version=spec_version,
        key_conforms=conforms,
        **fields,
    )


def _s3_event(doc: dict[str, Any], spec_version: int) -> Parsed:
    records = doc.get("Records")
    if not isinstance(records, list) or not records:
        return Unknown("Records missing or empty")
    jobs: list[Job] = []
    for record in records:
        if not isinstance(record, dict) or record.get("eventSource") != "aws:s3":
            return Unknown("record is not an aws:s3 event")
        if not str(record.get("eventName", "")).startswith("ObjectCreated:"):
            return Unknown(f"unexpected eventName {record.get('eventName')!r}")
        s3 = record.get("s3") or {}
        obj = s3.get("object") or {}
        job = _job(
            (s3.get("bucket") or {}).get("name"),
            obj.get("key"),
            source="s3",
            spec_version=spec_version,
            version_id=_opt_str(obj.get("versionId")),
            etag=_opt_str(obj.get("eTag")),
            size=_opt_int(obj.get("size")),
            event_time_ms=_iso_ms(record.get("eventTime")),
        )
        if job is None:
            return Unknown("record without bucket or key")
        jobs.append(job)
    return jobs


def _guardduty(doc: dict[str, Any], spec_version: int) -> Parsed:
    detail = doc.get("detail") or {}
    obj = detail.get("s3ObjectDetails") or {}
    result = detail.get("scanResultDetails") or {}
    job = _job(
        obj.get("bucketName"),
        obj.get("objectKey"),
        source="guardduty",
        spec_version=spec_version,
        version_id=_opt_str(obj.get("versionId")),
        etag=_opt_str(obj.get("eTag")),
        size=None,
        event_time_ms=_iso_ms(doc.get("time")),
        scan_status=_opt_str(detail.get("scanStatus")),
        scan_result=_opt_str(result.get("scanResultStatus")),
    )
    return [job] if job else Unknown("guardduty result without bucket or key")


def _backfill(doc: dict[str, Any]) -> Parsed:
    if doc.get("schema") != 1:
        return Unknown(f"unsupported backfill schema {doc.get('schema')!r}")
    spec = doc.get("spec_version")
    if not isinstance(spec, int) or isinstance(spec, bool) or spec < 1:
        return Unknown("backfill message without a valid spec_version")
    job = _job(
        doc.get("bucket"),
        doc.get("key"),
        source="backfill",
        spec_version=spec,
        version_id=_opt_str(doc.get("version_id")),
        etag=None,
        size=None,
        event_time_ms=None,
    )
    return [job] if job else Unknown("backfill message without bucket or key")


def parse(body: str, default_spec_version: int = 1) -> Parsed:
    try:
        doc = json.loads(body)
    except (ValueError, TypeError, RecursionError):
        return Unknown("body is not JSON")
    if not isinstance(doc, dict):
        return Unknown("body is not a JSON object")
    try:
        if doc.get("Event") == "s3:TestEvent":
            return TestEvent(bucket=_opt_str(doc.get("Bucket")))
        if "Records" in doc:
            return _s3_event(doc, default_spec_version)
        if doc.get("source") == "aws.guardduty":
            return _guardduty(doc, default_spec_version)
        if doc.get("type") == "backfill":
            return _backfill(doc)
    except (AttributeError, TypeError) as exc:  # wrong types deep inside an otherwise valid shape
        return Unknown(f"malformed message: {exc}")
    return Unknown("unrecognised message shape")


def with_delivery(
    job: Job, *, lane: str, message_id: str, receipt_handle: str, receive_count: int, sent_ts_ms: int | None
) -> Job:
    return replace(
        job,
        lane=lane,
        message_id=message_id,
        receipt_handle=receipt_handle,
        receive_count=receive_count,
        sent_ts_ms=sent_ts_ms,
    )
