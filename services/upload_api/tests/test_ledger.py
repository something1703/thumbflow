from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

import pytest
from botocore.exceptions import ClientError

from upload_api.ledger import TTL_S, AlreadyExists, get_public, iso, put_awaiting

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table

IMAGE = "0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b"
NOW = 1_797_242_400_123


def write(table: Table, image_id: str = IMAGE) -> dict[str, Any]:
    return put_awaiting(
        table,
        image_id=image_id,
        run_id="run-1",
        bucket="b",
        key=f"uploads/{image_id}/original.jpg",
        content_type="image/jpeg",
        size_bytes=1234,
        now_ms=NOW,
    )


def test_iso_is_millisecond_utc() -> None:
    assert iso(NOW) == "2026-12-14T10:00:00.123Z"


def test_put_awaiting_writes_the_contract_item(table: Table) -> None:
    write(table)
    item = table.get_item(Key={"image_id": IMAGE})["Item"]
    assert item["status"] == "AWAITING_UPLOAD"
    assert item["run_id"] == "run-1"
    assert item["created_at"] == item["updated_at"] == "2026-12-14T10:00:00.123Z"
    assert item["src_bucket"] == "b"
    assert item["src_key"] == f"uploads/{IMAGE}/original.jpg"
    assert item["src_content_type"] == "image/jpeg"
    assert item["src_bytes"] == 1234
    assert item["t_accepted"] == NOW
    assert item["version"] == 1
    assert item["expires_at"] == NOW // 1000 + TTL_S  # TTL attribute is epoch seconds, now + 24 h
    assert TTL_S == 86_400
    assert "lane" not in item  # the worker sets the lane on claim


def test_conditional_put_never_overwrites(table: Table) -> None:
    write(table)
    table.update_item(
        Key={"image_id": IMAGE},
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":s": "DONE"},
    )
    with pytest.raises(AlreadyExists):
        write(table)
    assert table.get_item(Key={"image_id": IMAGE})["Item"]["status"] == "DONE"


def test_other_dynamodb_errors_propagate(aws: None) -> None:
    import boto3

    missing = boto3.resource("dynamodb", region_name="ap-south-1").Table("does-not-exist")
    with pytest.raises(ClientError) as info:
        write(missing)
    assert info.value.response["Error"]["Code"] == "ResourceNotFoundException"


def test_get_public_unknown_is_none(table: Table) -> None:
    assert get_public(table, IMAGE, "https://cdn") is None


def test_get_public_hides_lease_fields_and_builds_urls(table: Table) -> None:
    table.put_item(
        Item={
            "image_id": IMAGE,
            "status": "DONE",
            "spec_version": 1,
            "lease_owner": "task-1",
            "lease_expires_at": 123,
            "width": 4000,
            "megapixels": Decimal("12.5"),
            "outputs": {
                "sm.webp": {"key": "k", "bytes": 10},
                "md.jpg": {"key": "k2", "bytes": 20},
                "../evil": {"key": "x"},
            },
        }
    )
    item = get_public(table, IMAGE, "https://cdn")
    assert item is not None
    assert "lease_owner" not in item
    assert "lease_expires_at" not in item
    assert item["width"] == 4000
    assert item["megapixels"] == 12.5
    assert item["urls"] == {
        "md.jpg": f"https://cdn/t/{IMAGE}/v1/md.jpg",
        "sm.webp": f"https://cdn/t/{IMAGE}/v1/sm.webp",
    }  # only well-formed output names become URLs


def test_get_public_without_outputs_has_empty_urls(table: Table) -> None:
    write(table)
    item = get_public(table, IMAGE, "")
    assert item is not None
    assert item["urls"] == {}
    assert item["status"] == "AWAITING_UPLOAD"
