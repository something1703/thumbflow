"""The presigned POST policy is the security boundary for uploads: decode it and assert every condition."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from typing import Any

import pytest

from tests.conftest import BUCKET
from upload_api import app
from upload_api.presign import presigned_post

KEY = "uploads/0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b/original.jpg"


def decode(post: dict[str, Any]) -> dict[str, Any]:
    decoded: dict[str, Any] = json.loads(base64.b64decode(post["fields"]["policy"]))
    return decoded


@pytest.fixture
def post(aws: None) -> dict[str, Any]:
    return presigned_post(
        app._s3("ap-south-1"),
        bucket=BUCKET,
        key=KEY,
        content_type="image/jpeg",
        run_id="run-1",
        max_bytes=15_728_640,
        expiry_s=300,
    )


def test_url_is_the_regional_virtual_hosted_endpoint(post: dict[str, Any]) -> None:
    assert post["url"] == f"https://{BUCKET}.s3.ap-south-1.amazonaws.com/"


def test_policy_has_exactly_the_documented_conditions(post: dict[str, Any]) -> None:
    conditions = decode(post)["conditions"]
    dict_conditions = {k: v for c in conditions if isinstance(c, dict) for k, v in c.items()}
    assert dict_conditions["bucket"] == BUCKET
    assert dict_conditions["key"] == KEY  # exact key, not a prefix
    assert dict_conditions["Content-Type"] == "image/jpeg"  # exact, not starts-with
    assert dict_conditions["x-amz-meta-run-id"] == "run-1"
    assert ["content-length-range", 1, 15_728_640] in conditions
    # nothing that loosens the policy: no starts-with, no wildcard on key or type
    assert not [c for c in conditions if isinstance(c, list) and c[0] == "starts-with"]
    assert all(v != "" for v in dict_conditions.values())


def test_policy_expires_in_300_seconds(post: dict[str, Any]) -> None:
    expiration = datetime.strptime(decode(post)["expiration"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    remaining = (expiration - datetime.now(UTC)).total_seconds()
    assert 290 <= remaining <= 301


def test_fields_carry_signature_and_pin_the_values(post: dict[str, Any]) -> None:
    fields = post["fields"]
    assert fields["key"] == KEY
    assert fields["Content-Type"] == "image/jpeg"
    assert fields["x-amz-meta-run-id"] == "run-1"
    assert fields["x-amz-algorithm"] == "AWS4-HMAC-SHA256"
    for name in ("policy", "x-amz-signature", "x-amz-credential", "x-amz-date"):
        assert fields[name]
    assert "ap-south-1/s3/aws4_request" in fields["x-amz-credential"]


def test_every_signed_condition_has_a_matching_form_field(post: dict[str, Any]) -> None:
    """A condition without a form field would make every browser upload fail with a policy error."""
    conditions = decode(post)["conditions"]
    names = {k for c in conditions if isinstance(c, dict) for k in c}
    assert names <= {"bucket", *post["fields"]}


def test_custom_limits_flow_into_the_policy(aws: None) -> None:
    custom = presigned_post(
        app._s3("ap-south-1"),
        bucket=BUCKET,
        key=KEY,
        content_type="image/webp",
        run_id="abc",
        max_bytes=1000,
        expiry_s=60,
    )
    assert ["content-length-range", 1, 1000] in decode(custom)["conditions"]
    assert decode(custom)["expiration"]
