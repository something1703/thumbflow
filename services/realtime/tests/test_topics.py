from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from realtime.topics import FIREHOSE, image_topic, parse_topic
from tests.conftest import IMG


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("firehose", FIREHOSE),
        ("FireHose", FIREHOSE),
        (f"image:{IMG}", f"image:{IMG}"),
        (f"image:{IMG.upper()}", f"image:{IMG}"),
        (f" image:{IMG} ", f"image:{IMG}"),
    ],
)
def test_accepted(raw: str, expected: str) -> None:
    assert parse_topic(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        None,
        5,
        "",
        "image:",
        "image:123",
        f"image:{IMG}x",
        f"images:{IMG}",
        "firehose2",
        "image:../../x",
        "a" * 200,
        f"image:{IMG}\nx",
    ],
)
def test_rejected(raw: object) -> None:
    assert parse_topic(raw) is None


@given(st.text(max_size=80))
def test_parse_never_raises_and_is_idempotent(raw: str) -> None:
    topic = parse_topic(raw)
    assert topic is None or parse_topic(topic) == topic


def test_image_topic_lowercases() -> None:
    assert image_topic(IMG.upper()) == f"image:{IMG}"
