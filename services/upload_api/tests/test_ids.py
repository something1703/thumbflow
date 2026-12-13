from __future__ import annotations

import uuid

import pytest
from hypothesis import given
from hypothesis import strategies as st

from upload_api.ids import RUN_ID_RE, originals_key, parse_image_id, thumbnail_path, uuid7


def test_uuid7_shape_and_time_order() -> None:
    first, second = uuid7(1_700_000_000_000), uuid7(1_700_000_000_001)
    for value in (first, second):
        parsed = uuid.UUID(value)
        assert parsed.version == 7
        assert parsed.variant == uuid.RFC_4122
        assert value == value.lower()
    assert first < second
    assert int(first.replace("-", "")[:12], 16) == 1_700_000_000_000


def test_uuid7_default_clock_and_uniqueness() -> None:
    ids = {uuid7() for _ in range(500)}
    assert len(ids) == 500


@given(st.integers(min_value=0, max_value=2**48 - 1))
def test_uuid7_embeds_any_48_bit_timestamp(ms: int) -> None:
    assert int(uuid7(ms).replace("-", "")[:12], 16) == ms


@pytest.mark.parametrize(
    "value",
    [
        "",
        "nope",
        "0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5",
        "{0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b}",
        "0193a1b2c3d47e5f8a9b0c1d2e3f4a5b",
    ],
)
def test_parse_image_id_rejects_non_canonical(value: str) -> None:
    assert parse_image_id(value) is None


def test_parse_image_id_lowercases_canonical_uuid() -> None:
    value = "0193A1B2-C3D4-7E5F-8A9B-0C1D2E3F4A5B"
    assert parse_image_id(value) == value.lower()


def test_parse_image_id_tolerates_wrong_types() -> None:
    assert parse_image_id(None) is None  # type: ignore[arg-type]


def test_keys_and_paths() -> None:
    assert originals_key("abc", "jpg") == "uploads/abc/original.jpg"
    assert thumbnail_path("abc", 2, "xl.webp") == "/t/abc/v2/xl.webp"


@pytest.mark.parametrize(
    ("value", "ok"), [("adhoc", True), ("a-1", True), ("ab", False), ("A-1", False), ("a_1", False)]
)
def test_run_id_regex(value: str, ok: bool) -> None:
    assert bool(RUN_ID_RE.fullmatch(value)) is ok
