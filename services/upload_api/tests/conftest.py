"""Shared fixtures: fake credentials, moto-backed ledger, Powertools switched to test mode."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

import boto3
import pytest
from aws_lambda_powertools.utilities.parameters.base import DEFAULT_PROVIDERS
from moto import mock_aws

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table

REGION = "ap-south-1"
BUCKET = "uc15-test-originals-123456789012"
TABLE = "uc15-test-images"
SETTINGS = {
    "ORIGINALS_BUCKET": BUCKET,
    "TABLE_NAME": TABLE,
    "MAX_BYTES": "15728640",
    "ALLOWED_TYPES": "image/jpeg,image/png,image/webp",
    "CDN_BASE": "https://cdn.example.test",
    "POST_EXPIRY_S": "300",
}

_ENV = {
    "AWS_ACCESS_KEY_ID": "testing",
    "AWS_SECRET_ACCESS_KEY": "testing",
    "AWS_SECURITY_TOKEN": "fake-session-token-0123456789",
    "AWS_SESSION_TOKEN": "fake-session-token-0123456789",
    "AWS_DEFAULT_REGION": REGION,
    "AWS_REGION": REGION,
    "POWERTOOLS_TRACE_DISABLED": "1",
    "POWERTOOLS_METRICS_NAMESPACE": "UC15/Pipeline",
    "POWERTOOLS_SERVICE_NAME": "upload-api",
    "POWERTOOLS_LOG_LEVEL": "WARNING",
}


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in ("PARAM_PREFIX", "FAULT_MODE", *SETTINGS):
        monkeypatch.delenv(name, raising=False)
    for name, value in _ENV.items():
        monkeypatch.setenv(name, value)
    DEFAULT_PROVIDERS.clear()
    from upload_api import app

    app._table.cache_clear()
    app._s3.cache_clear()
    yield
    DEFAULT_PROVIDERS.clear()


@pytest.fixture
def settings_env(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    return dict(SETTINGS)


@pytest.fixture
def aws() -> Iterator[None]:
    with mock_aws():
        yield


@pytest.fixture
def table(aws: None) -> Table:
    ddb: Any = boto3.resource("dynamodb", region_name=REGION)
    ddb.create_table(
        TableName=TABLE,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": "image_id", "AttributeType": "S"}],
        KeySchema=[{"AttributeName": "image_id", "KeyType": "HASH"}],
    )
    return ddb.Table(TABLE)  # type: ignore[no-any-return]


def http_event(method: str, path: str, body: str | None = None, *, base64: bool = False) -> dict[str, Any]:
    """An API Gateway HTTP API (payload 2.0) event."""
    return {
        "version": "2.0",
        "routeKey": f"{method} {path}",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"content-type": "application/json", "host": "api.example.test"},
        "requestContext": {
            "accountId": "123456789012",
            "apiId": "api",
            "domainName": "api.example.test",
            "http": {
                "method": method,
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.9",
                "userAgent": "pytest",
            },
            "requestId": "req-1",
            "routeKey": f"{method} {path}",
            "stage": "$default",
            "time": "14/Dec/2026:10:00:00 +0000",
            "timeEpoch": 1_797_242_400_000,
        },
        "body": body,
        "isBase64Encoded": base64,
    }
