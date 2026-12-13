"""Subscription topics (02-contracts §10): `firehose` or `image:<uuid>`."""

from __future__ import annotations

import re

FIREHOSE = "firehose"
_IMAGE_TOPIC = re.compile(r"^image:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")
_MAX_LEN = 64


def parse_topic(raw: object) -> str | None:
    """Return the canonical topic, or None if the value is not an accepted topic."""
    if not isinstance(raw, str) or len(raw) > _MAX_LEN:
        return None
    topic = raw.strip().lower()
    if topic == FIREHOSE or _IMAGE_TOPIC.fullmatch(topic):
        return topic
    return None


def image_topic(image_id: str) -> str:
    return f"image:{image_id.lower()}"
