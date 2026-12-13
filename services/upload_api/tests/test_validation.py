from __future__ import annotations

import json
from typing import Any

import pytest

from upload_api.validation import UploadRequest, ValidationFailure, parse_upload_request

ALLOWED = ("image/jpeg", "image/png", "image/webp")
MAX = 15_728_640


def body(**overrides: Any) -> str:
    base: dict[str, Any] = {
        "filename": "IMG_1.jpg",
        "content_type": "image/jpeg",
        "size_bytes": 1000,
        "run_id": "adhoc",
    }
    base.update(overrides)
    return json.dumps({k: v for k, v in base.items() if v is not ...})


@pytest.mark.parametrize(
    ("content_type", "ext"),
    [("image/jpeg", "jpg"), ("image/png", "png"), ("image/webp", "webp"), (" IMAGE/PNG ", "png")],
)
def test_accepts_allowlisted_types(content_type: str, ext: str) -> None:
    req = parse_upload_request(body(content_type=content_type), ALLOWED, MAX)
    assert req.ext == ext
    assert req.content_type == content_type.strip().lower()


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (None, "INVALID_BODY"),
        ("", "INVALID_BODY"),
        ("{not json", "INVALID_BODY"),
        ("[1,2]", "INVALID_BODY"),
        ('"text"', "INVALID_BODY"),
        (body(content_type="image/svg+xml"), "UNSUPPORTED_TYPE"),
        (body(content_type="image/gif"), "UNSUPPORTED_TYPE"),
        (body(content_type="application/pdf"), "UNSUPPORTED_TYPE"),
        (body(content_type=7), "UNSUPPORTED_TYPE"),
        (body(content_type=None), "UNSUPPORTED_TYPE"),
        (json.dumps({"size_bytes": 5, "run_id": "adhoc"}), "UNSUPPORTED_TYPE"),
        (body(size_bytes=0), "INVALID_SIZE"),
        (body(size_bytes=-1), "INVALID_SIZE"),
        (body(size_bytes="100"), "INVALID_SIZE"),
        (body(size_bytes=1.5), "INVALID_SIZE"),
        (body(size_bytes=True), "INVALID_SIZE"),
        (body(size_bytes=None), "INVALID_SIZE"),
        (body(size_bytes=MAX + 1), "TOO_LARGE"),
        (body(run_id="ab"), "INVALID_RUN_ID"),
        (body(run_id="UPPER"), "INVALID_RUN_ID"),
        (body(run_id="has space"), "INVALID_RUN_ID"),
        (body(run_id="../etc"), "INVALID_RUN_ID"),
        (body(run_id="x" * 41), "INVALID_RUN_ID"),
        (body(run_id=5), "INVALID_RUN_ID"),
        (body(run_id=""), "INVALID_RUN_ID"),
        (body(run_id="abc\n"), "INVALID_RUN_ID"),
        (body(filename="f" * 256), "INVALID_FILENAME"),
        (body(filename=12), "INVALID_FILENAME"),
    ],
)
def test_rejects_with_stable_code(raw: str | None, code: str) -> None:
    with pytest.raises(ValidationFailure) as info:
        parse_upload_request(raw, ALLOWED, MAX)
    assert info.value.code == code
    assert info.value.message


@pytest.mark.parametrize("size", [1, 4_194_304, MAX])
def test_size_boundaries_inclusive(size: int) -> None:
    assert parse_upload_request(body(size_bytes=size), ALLOWED, MAX).size_bytes == size


@pytest.mark.parametrize("run_id", ["abc", "a-b-c", "x" * 40, "run-2026-12-14", "000"])
def test_run_id_boundaries(run_id: str) -> None:
    assert parse_upload_request(body(run_id=run_id), ALLOWED, MAX).run_id == run_id


def test_run_id_defaults_to_adhoc_and_filename_is_optional() -> None:
    req = parse_upload_request(json.dumps({"content_type": "image/png", "size_bytes": 10}), ALLOWED, MAX)
    assert req == UploadRequest(content_type="image/png", size_bytes=10, run_id="adhoc", ext="png")


def test_allowlist_is_configurable() -> None:
    with pytest.raises(ValidationFailure) as info:
        parse_upload_request(body(content_type="image/png"), ("image/jpeg",), MAX)
    assert info.value.code == "UNSUPPORTED_TYPE"


def test_filename_never_reaches_the_request() -> None:
    req = parse_upload_request(body(filename="../../evil.jpg"), ALLOWED, MAX)
    assert "evil" not in repr(req)
