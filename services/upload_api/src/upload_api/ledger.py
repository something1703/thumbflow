"""Ledger access for the API (contracts §5-6): create AWAITING_UPLOAD items and read sanitised status."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from botocore.exceptions import ClientError

from upload_api.ids import OUTPUT_NAME_RE, thumbnail_path

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table

AWAITING = "AWAITING_UPLOAD"
TTL_S = 24 * 3600
HIDDEN_FIELDS = frozenset({"lease_owner", "lease_expires_at"})


class AlreadyExists(Exception):
    pass


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"


def put_awaiting(
    table: Table,
    *,
    image_id: str,
    run_id: str,
    bucket: str,
    key: str,
    content_type: str,
    size_bytes: int,
    now_ms: int,
) -> dict[str, Any]:
    """PutItem AWAITING_UPLOAD with TTL now+24 h, only if the id is new."""
    created = iso(now_ms)
    item: dict[str, Any] = {
        "image_id": image_id,
        "run_id": run_id,
        "created_at": created,
        "updated_at": created,
        "status": AWAITING,
        "src_bucket": bucket,
        "src_key": key,
        "src_content_type": content_type,
        "src_bytes": size_bytes,
        "t_accepted": now_ms,
        "version": 1,
        "expires_at": now_ms // 1000 + TTL_S,
    }
    try:
        table.put_item(Item=item, ConditionExpression="attribute_not_exists(image_id)")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise AlreadyExists(image_id) from exc
        raise
    return item


def _plain(value: Any) -> Any:
    """DynamoDB Decimals -> int/float, recursively, so the item serialises as JSON."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list | set | tuple):
        return [_plain(v) for v in value]
    return value


def get_public(table: Table, image_id: str, cdn_base: str) -> dict[str, Any] | None:
    """The ledger item minus lease fields, plus `urls` for each output (contracts §9)."""
    found = table.get_item(Key={"image_id": image_id}, ConsistentRead=True).get("Item")
    if found is None:
        return None
    item = {k: _plain(v) for k, v in found.items() if k not in HIDDEN_FIELDS}
    outputs = item.get("outputs")
    spec = item.get("spec_version")
    urls: dict[str, str] = {}
    if isinstance(outputs, dict) and isinstance(spec, int):
        for name in sorted(outputs):
            if OUTPUT_NAME_RE.fullmatch(name):
                urls[name] = cdn_base + thumbnail_path(image_id, spec, name)
    item["urls"] = urls
    return item
