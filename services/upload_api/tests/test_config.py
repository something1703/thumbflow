from __future__ import annotations

import boto3
import pytest
from pydantic import ValidationError

from tests.conftest import BUCKET, REGION, TABLE
from upload_api import config
from upload_api.config import fault_mode, load_settings


def test_settings_from_environment(settings_env: dict[str, str]) -> None:
    s = load_settings()
    assert (s.originals_bucket, s.table_name) == (BUCKET, TABLE)
    assert s.max_bytes == 15_728_640
    assert s.allowed_types == ("image/jpeg", "image/png", "image/webp")
    assert s.post_expiry_s == 300
    assert s.region == REGION
    assert s.cdn_base == "https://cdn.example.test"


def test_defaults_when_optional_values_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORIGINALS_BUCKET", BUCKET)
    monkeypatch.setenv("TABLE_NAME", TABLE)
    s = load_settings()
    assert s.max_bytes == 15_728_640
    assert s.post_expiry_s == 300
    assert s.cdn_base == ""


@pytest.mark.parametrize("missing", ["ORIGINALS_BUCKET", "TABLE_NAME"])
def test_required_settings(monkeypatch: pytest.MonkeyPatch, settings_env: dict[str, str], missing: str) -> None:
    monkeypatch.delenv(missing)
    with pytest.raises(ValidationError):
        load_settings()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MAX_BYTES", "0"),
        ("MAX_BYTES", "-5"),
        ("MAX_BYTES", "lots"),
        ("POST_EXPIRY_S", "5"),
        ("POST_EXPIRY_S", "100000"),
        ("ALLOWED_TYPES", "image/svg+xml"),
        ("ALLOWED_TYPES", "image/jpeg,text/html"),
        ("ALLOWED_TYPES", " , "),
    ],
)
def test_invalid_values_are_refused(
    monkeypatch: pytest.MonkeyPatch, settings_env: dict[str, str], name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        load_settings()


@pytest.mark.parametrize(
    ("raw", "expected"), [("/", ""), ("https://d1.cloudfront.net/", "https://d1.cloudfront.net"), ("", "")]
)
def test_cdn_base_normalised(
    monkeypatch: pytest.MonkeyPatch, settings_env: dict[str, str], raw: str, expected: str
) -> None:
    monkeypatch.setenv("CDN_BASE", raw)
    assert load_settings().cdn_base == expected


def test_parameter_store_values_with_env_override(aws: None, monkeypatch: pytest.MonkeyPatch) -> None:
    ssm = boto3.client("ssm", region_name=REGION)
    for name, value in {
        "ORIGINALS_BUCKET": BUCKET,
        "TABLE_NAME": TABLE,
        "MAX_BYTES": "1000",
        "ALLOWED_TYPES": "image/png",
        "CDN_BASE": "/",
        "POST_EXPIRY_S": "120",
    }.items():
        ssm.put_parameter(Name=f"/uc15/test/api/{name}", Value=value, Type="String")
    ssm.put_parameter(Name="/uc15/test/worker/MAX_BYTES", Value="1", Type="String")  # other path: never read
    monkeypatch.setenv("PARAM_PREFIX", "/uc15/test/api/")
    s = load_settings()
    assert (s.originals_bucket, s.max_bytes, s.allowed_types, s.post_expiry_s, s.cdn_base) == (
        BUCKET,
        1000,
        ("image/png",),
        120,
        "",
    )

    # a plain env var wins over the parameter (local runs)
    monkeypatch.setenv("MAX_BYTES", "2000")
    assert load_settings().max_bytes == 2000


def test_parameter_values_are_cached_for_60_seconds(aws: None, monkeypatch: pytest.MonkeyPatch) -> None:
    ssm = boto3.client("ssm", region_name=REGION)
    ssm.put_parameter(Name="/uc15/test/api/ORIGINALS_BUCKET", Value=BUCKET, Type="String")
    ssm.put_parameter(Name="/uc15/test/api/TABLE_NAME", Value=TABLE, Type="String")
    ssm.put_parameter(Name="/uc15/test/api/MAX_BYTES", Value="1000", Type="String")
    monkeypatch.setenv("PARAM_PREFIX", "/uc15/test/api")
    assert load_settings().max_bytes == 1000
    ssm.put_parameter(Name="/uc15/test/api/MAX_BYTES", Value="2000", Type="String", Overwrite=True)
    assert load_settings().max_bytes == 1000  # still inside the cache window
    assert config.PARAM_CACHE_S == 60


@pytest.mark.parametrize(
    ("raw", "expected"), [("api_5xx", "api_5xx"), (" API_5XX ", "api_5xx"), ("none", "none"), ("bogus", "none")]
)
def test_fault_mode_env(monkeypatch: pytest.MonkeyPatch, raw: str, expected: str) -> None:
    monkeypatch.setenv("FAULT_MODE", raw)
    assert fault_mode() == expected


def test_fault_mode_defaults_to_the_baked_build_value(monkeypatch: pytest.MonkeyPatch) -> None:
    assert fault_mode() == "none"
    monkeypatch.setattr(config._build, "FAULT_MODE", "api_5xx")
    assert fault_mode() == "api_5xx"
