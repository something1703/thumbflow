"""Handler tests through real API Gateway HTTP API (payload 2.0) events, with moto behind the ledger."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, cast

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from tests.conftest import BUCKET, http_event
from upload_api import app as app_module
from upload_api.app import handler

if TYPE_CHECKING:
    from aws_lambda_powertools.utilities.typing import LambdaContext
    from mypy_boto3_dynamodb.service_resource import Table


@dataclass
class Ctx:
    function_name: str = "uc15-test-upload-api"
    memory_limit_in_mb: int = 256
    invoked_function_arn: str = "arn:aws:lambda:ap-south-1:123456789012:function:uc15-test-upload-api:live"
    aws_request_id: str = "00000000-0000-0000-0000-000000000000"


CTX = cast("LambdaContext", Ctx())


def call(event: dict[str, Any]) -> tuple[int, dict[str, Any], dict[str, str]]:
    out = handler(event, CTX)
    return out["statusCode"], json.loads(out["body"]), out.get("headers", {})


def post_upload(**fields: Any) -> dict[str, Any]:
    payload = {"filename": "IMG_2041.jpg", "content_type": "image/jpeg", "size_bytes": 4_194_304, "run_id": "adhoc"}
    payload.update(fields)
    return http_event("POST", "/v1/uploads", json.dumps(payload))


@pytest.fixture
def api(table: Table, settings_env: dict[str, str]) -> Table:
    return table


def test_post_uploads_happy_path(api: Table) -> None:
    status, body, headers = call(post_upload())
    assert status == 201
    assert headers["Cache-Control"] == "no-store"
    image_id = body["image_id"]
    assert body["status_url"] == f"/api/v1/images/{image_id}"
    assert body["ws_topic"] == f"image:{image_id}"
    assert body["upload"]["url"] == f"https://{BUCKET}.s3.ap-south-1.amazonaws.com/"
    fields = body["upload"]["fields"]
    assert fields["key"] == f"uploads/{image_id}/original.jpg"
    assert fields["Content-Type"] == "image/jpeg"
    assert fields["x-amz-meta-run-id"] == "adhoc"
    assert fields["x-amz-security-token"]  # role credentials are temporary
    expires = datetime.strptime(body["expires_at"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    assert 290 <= (expires - datetime.now(UTC)).total_seconds() <= 301

    item = api.get_item(Key={"image_id": image_id})["Item"]
    assert item["status"] == "AWAITING_UPLOAD"
    assert item["src_key"] == fields["key"]
    assert item["src_bytes"] == 4_194_304
    assert item["expires_at"] > Decimal(datetime.now(UTC).timestamp()) + 86_000


@pytest.mark.parametrize(("content_type", "ext"), [("image/png", "png"), ("image/webp", "webp")])
def test_extension_follows_content_type(api: Table, content_type: str, ext: str) -> None:
    status, body, _ = call(post_upload(content_type=content_type))
    assert status == 201
    assert body["upload"]["fields"]["key"].endswith(f"/original.{ext}")


def test_image_ids_are_unique_uuid7(api: Table) -> None:
    ids = {call(post_upload())[1]["image_id"] for _ in range(20)}
    assert len(ids) == 20
    assert all(i[14] == "7" for i in ids)


def test_base64_encoded_body(api: Table) -> None:
    raw = json.dumps({"content_type": "image/png", "size_bytes": 10, "run_id": "adhoc"})
    event = http_event("POST", "/v1/uploads", base64.b64encode(raw.encode()).decode(), base64=True)
    assert call(event)[0] == 201


def test_api_prefix_is_stripped(api: Table) -> None:
    event = post_upload()
    event["rawPath"] = event["requestContext"]["http"]["path"] = "/api/v1/uploads"
    assert call(event)[0] == 201


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"content_type": "image/svg+xml"}, "UNSUPPORTED_TYPE"),
        ({"size_bytes": 0}, "INVALID_SIZE"),
        ({"size_bytes": 15_728_641}, "TOO_LARGE"),
        ({"run_id": "NOPE!"}, "INVALID_RUN_ID"),
    ],
)
def test_validation_errors_are_400_and_write_nothing(api: Table, overrides: dict[str, Any], code: str) -> None:
    status, body, headers = call(post_upload(**overrides))
    assert status == 400
    assert body["error"]["code"] == code
    assert body["error"]["message"]
    assert headers["Cache-Control"] == "no-store"
    assert api.scan()["Items"] == []


@pytest.mark.parametrize("raw", [None, "", "not json", "[]"])
def test_bad_bodies_are_400(api: Table, raw: str | None) -> None:
    status, body, _ = call(http_event("POST", "/v1/uploads", raw))
    assert status == 400
    assert body["error"]["code"] == "INVALID_BODY"


def test_unknown_route_and_method(api: Table) -> None:
    assert call(http_event("GET", "/v1/nothing"))[0] == 404
    status, body, _ = call(http_event("DELETE", "/v1/uploads"))
    assert status in (404, 405)
    assert body


def test_ledger_down_is_503_and_no_credentials_in_response(api: Table, monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        def put_item(self, **_: Any) -> None:
            raise EndpointConnectionError(endpoint_url="https://dynamodb.test")

    monkeypatch.setattr(app_module, "_table", lambda *_: Broken())
    status, body, _ = call(post_upload())
    assert status == 503
    assert body["error"]["code"] == "LEDGER_UNAVAILABLE"
    assert "x-amz-signature" not in json.dumps(body)


def test_dynamodb_throttling_is_503(api: Table, monkeypatch: pytest.MonkeyPatch) -> None:
    class Throttled:
        def put_item(self, **_: Any) -> None:
            raise ClientError(
                {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "slow"}}, "PutItem"
            )

    monkeypatch.setattr(app_module, "_table", lambda *_: Throttled())
    assert call(post_upload())[0] == 503


def test_id_collision_retries_with_a_fresh_id(api: Table, monkeypatch: pytest.MonkeyPatch) -> None:
    ids = iter(["0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b"] * 2 + ["0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5c"])
    monkeypatch.setattr(app_module, "uuid7", lambda _now: next(ids))
    assert call(post_upload())[1]["image_id"].endswith("5b")
    status, body, _ = call(post_upload())  # collides with the stored one, then succeeds
    assert status == 201
    assert body["image_id"].endswith("5c")


def test_persistent_collision_gives_up_with_503(api: Table, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_module, "uuid7", lambda _now: "0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b")
    assert call(post_upload())[0] == 201
    assert call(post_upload())[0] == 503


def test_presigned_fields_are_never_logged(api: Table, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG")
    status, body, _ = call(post_upload())
    assert status == 201
    # Our own logger only: botocore's DEBUG wire log (SigV4 headers of the DynamoDB call) is not application logging.
    mine = [r for r in caplog.records if r.name == "upload-api"]
    assert mine
    logged = repr([r.__dict__ for r in mine])
    fields = body["upload"]["fields"]
    for name in ("x-amz-signature", "policy", "x-amz-security-token", "x-amz-credential"):
        assert fields[name] not in logged
    assert "upload_accepted" in logged


# ---- GET /v1/images/{id}

IMAGE = "0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b"


def test_get_image_returns_sanitised_item_with_cdn_urls(api: Table) -> None:
    api.put_item(
        Item={
            "image_id": IMAGE,
            "status": "DONE",
            "spec_version": 1,
            "lease_owner": "t",
            "lease_expires_at": 1,
            "outputs": {"md.webp": {"key": "t/x/v1/md.webp", "bytes": 5}},
            "end_to_end_ms": 1234,
        }
    )
    status, body, headers = call(http_event("GET", f"/v1/images/{IMAGE}"))
    assert status == 200
    assert headers["Cache-Control"] == "no-store"
    assert body["status"] == "DONE"
    assert body["end_to_end_ms"] == 1234
    assert "lease_owner" not in body
    assert body["urls"] == {"md.webp": f"https://cdn.example.test/t/{IMAGE}/v1/md.webp"}


def test_get_image_uppercase_id_is_canonicalised(api: Table) -> None:
    api.put_item(Item={"image_id": IMAGE, "status": "PROCESSING"})
    assert call(http_event("GET", f"/v1/images/{IMAGE.upper()}"))[1]["status"] == "PROCESSING"


def test_get_image_unknown_is_404(api: Table) -> None:
    status, body, _ = call(http_event("GET", f"/v1/images/{IMAGE}"))
    assert status == 404
    assert body["error"]["code"] == "NOT_FOUND"


@pytest.mark.parametrize("bad", ["abc", "..%2f..", "0193a1b2c3d47e5f8a9b0c1d2e3f4a5b", "x" * 200])
def test_get_image_rejects_malformed_ids(api: Table, bad: str) -> None:
    status, body, _ = call(http_event("GET", f"/v1/images/{bad}"))
    assert status == 400
    assert body["error"]["code"] == "INVALID_IMAGE_ID"


def test_get_image_ledger_down_is_503(api: Table, monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        def get_item(self, **_: Any) -> None:
            raise ClientError({"Error": {"Code": "InternalServerError", "Message": "boom"}}, "GetItem")

    monkeypatch.setattr(app_module, "_table", lambda *_: Broken())
    assert call(http_event("GET", f"/v1/images/{IMAGE}"))[0] == 503


# ---- FAULT_MODE (canary rollback rehearsal, phase 4.9)


@pytest.mark.parametrize(
    "event",
    [
        post_upload(),
        http_event("GET", f"/v1/images/{IMAGE}"),
        http_event("GET", "/anything"),
        http_event("DELETE", "/x"),
    ],
)
def test_fault_mode_api_5xx_fails_every_request(event: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAULT_MODE", "api_5xx")
    status, body, _ = call(event)  # no settings, no AWS: the fault path must not depend on anything healthy
    assert status == 500
    assert body["error"]["code"] == "FAULT_INJECTED"


def test_fault_mode_none_serves_normally(api: Table, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAULT_MODE", "none")
    assert call(post_upload())[0] == 201
