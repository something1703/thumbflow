"""DynamoDB ledger: claim / complete / reject / retry with leases (02-contracts §5-6, ADR-003)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from botocore.exceptions import ClientError

from thumbnailer.messages import Job

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table

PROCESSING, DONE, REJECTED, FAILED, AWAITING = "PROCESSING", "DONE", "REJECTED", "FAILED", "AWAITING_UPLOAD"


@dataclass(frozen=True)
class Claimed:
    attempts: int
    item: dict[str, Any]


@dataclass(frozen=True)
class Duplicate:
    reason: str  # done | rejected | leased


@dataclass(frozen=True)
class Contended:
    """The claim lost a race but the winner's state no longer blocks us (lease expired meanwhile)."""

    reason: str


ClaimResult = Claimed | Duplicate | Contended


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"


def _conditional_failed(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


def num(value: object) -> int:
    """DynamoDB numbers come back as Decimal; anything missing or odd counts as 0."""
    if isinstance(value, int | Decimal | float):
        return int(value)
    if isinstance(value, str) and value.lstrip("-").isdigit():
        return int(value)
    return 0


def to_ddb(value: Any) -> Any:
    """Floats are not allowed by DynamoDB: convert recursively to Decimal."""
    if isinstance(value, float):
        return Decimal(str(round(value, 4)))
    if isinstance(value, dict):
        return {k: to_ddb(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_ddb(v) for v in value]
    return value


class Ledger:
    def __init__(self, table: Table, lease_ms: int) -> None:
        self._table = table
        self._lease_ms = lease_ms

    def claim(self, job: Job, owner: str, now: int | None = None) -> ClaimResult:
        t = now if now is not None else now_ms()
        src: dict[str, Any] = {":bucket": job.bucket, ":key": job.key}
        sets = ["src_bucket = :bucket", "src_key = :key"]
        for attr, placeholder, value in (
            ("src_version_id", ":ver", job.version_id),
            ("src_etag", ":etag", job.etag),
            ("src_bytes", ":bytes", job.size),
        ):
            if value is not None:
                sets.append(f"{attr} = {placeholder}")
                src[placeholder] = value
        if job.event_time_ms is not None:
            stamp = "t_scanned" if job.source == "guardduty" else "t_uploaded"
            sets.append(f"{stamp} = if_not_exists({stamp}, :evt)")
            src[":evt"] = job.event_time_ms
        if job.sent_ts_ms is not None:
            sets.append("t_queued = :queued")
            src[":queued"] = job.sent_ts_ms
        if job.scan_result is not None:
            sets.append("scan_result = :scan")
            src[":scan"] = job.scan_result
        expression = (
            "SET #s = :processing, lease_owner = :me, lease_expires_at = :exp, lane = :lane, "
            "attempts = if_not_exists(attempts, :zero) + :one, t_picked = :now, "
            "version = if_not_exists(version, :zero) + :one, updated_at = :iso, "
            "created_at = if_not_exists(created_at, :iso), " + ", ".join(sets) + " REMOVE expires_at"
        )
        condition = (
            "attribute_not_exists(image_id) OR #s IN (:awaiting, :failed) "
            "OR (#s = :processing AND lease_expires_at < :now) "
            "OR (#s = :done AND spec_version < :spec)"
        )
        try:
            response = self._table.update_item(
                Key={"image_id": job.image_id},
                UpdateExpression=expression,
                ConditionExpression=condition,
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":processing": PROCESSING,
                    ":awaiting": AWAITING,
                    ":failed": FAILED,
                    ":done": DONE,
                    ":me": owner,
                    ":exp": t + self._lease_ms,
                    ":lane": job.lane,
                    ":zero": 0,
                    ":one": 1,
                    ":now": t,
                    ":iso": iso(t),
                    ":spec": job.spec_version,
                    **src,
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if not _conditional_failed(exc):
                raise
            return self._why_not(job, owner, t)
        item = response.get("Attributes", {})
        return Claimed(attempts=num(item.get("attempts", 1)), item=dict(item))

    def _why_not(self, job: Job, owner: str, t: int) -> ClaimResult:
        item = self._table.get_item(Key={"image_id": job.image_id}, ConsistentRead=True).get("Item")
        if item is None:
            return Contended("item vanished after a failed condition")
        status = item.get("status")
        if status == DONE and num(item.get("spec_version")) >= job.spec_version:
            return Duplicate("done")
        if status == REJECTED:
            return Duplicate("rejected")
        if status == PROCESSING and num(item.get("lease_expires_at")) >= t:
            return Duplicate("leased" if item.get("lease_owner") != owner else "leased-by-me")
        return Contended(f"state changed during claim (status={status!s})")

    def extend(self, image_id: str, owner: str, now: int | None = None) -> bool:
        """Heartbeat: push the lease forward. False = the lease is no longer ours."""
        t = now if now is not None else now_ms()
        try:
            self._table.update_item(
                Key={"image_id": image_id},
                UpdateExpression="SET lease_expires_at = :exp",
                ConditionExpression="lease_owner = :me AND #s = :processing",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":exp": t + self._lease_ms, ":me": owner, ":processing": PROCESSING},
            )
        except ClientError as exc:
            if _conditional_failed(exc):
                return False
            raise
        return True

    def _finish(self, image_id: str, owner: str, sets: dict[str, Any], t: int) -> bool:
        # Every attribute goes through a placeholder name: several are DynamoDB reserved words (format, size...).
        fields = [(k, v) for k, v in sets.items() if k != "status" and v is not None]
        names = {f"#f{i}": k for i, (k, _) in enumerate(fields)}
        values = {f":f{i}": to_ddb(v) for i, (_, v) in enumerate(fields)}
        assignments = []
        for i, (k, _) in enumerate(fields):
            if k == "run_id":  # owned by the API when it exists (GSI key): never overwrite it
                assignments.append(f"#f{i} = if_not_exists(#f{i}, :f{i})")
            else:
                assignments.append(f"#f{i} = :f{i}")
        try:
            self._table.update_item(
                Key={"image_id": image_id},
                UpdateExpression="SET #s = :status, version = version + :one, updated_at = :iso, "
                + ", ".join(assignments)
                + " REMOVE lease_owner, lease_expires_at",
                ConditionExpression="lease_owner = :me",
                ExpressionAttributeNames={"#s": "status", **names},
                ExpressionAttributeValues={
                    ":status": sets["status"],
                    ":me": owner,
                    ":one": 1,
                    ":iso": iso(t),
                    **values,
                },
            )
        except ClientError as exc:
            if _conditional_failed(exc):
                return False  # LeaseLost
            raise
        return True

    def complete(self, image_id: str, owner: str, fields: dict[str, Any], now: int | None = None) -> bool:
        t = now if now is not None else now_ms()
        return self._finish(image_id, owner, {**fields, "status": DONE, "t_done": t}, t)

    def reject(
        self,
        image_id: str,
        owner: str,
        reason_code: str,
        reason_detail: str,
        extra: dict[str, Any] | None = None,
        now: int | None = None,
    ) -> bool:
        t = now if now is not None else now_ms()
        fields = {
            **(extra or {}),
            "status": REJECTED,
            "reason_code": reason_code,
            "reason_detail": reason_detail[:500],
            "t_done": t,
        }
        return self._finish(image_id, owner, fields, t)

    def record_retry(self, image_id: str, owner: str, error: str, now: int | None = None) -> bool:
        """Retryable failure: keep PROCESSING but expire our lease, so the redelivered message can claim."""
        t = now if now is not None else now_ms()
        try:
            self._table.update_item(
                Key={"image_id": image_id},
                UpdateExpression="SET last_error = :err, lease_expires_at = :now, updated_at = :iso",
                ConditionExpression="lease_owner = :me",
                ExpressionAttributeValues={":err": error[:500], ":now": t - 1, ":me": owner, ":iso": iso(t)},
            )
        except ClientError as exc:
            if _conditional_failed(exc):
                return False
            raise
        return True
