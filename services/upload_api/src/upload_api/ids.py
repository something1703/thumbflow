"""Identifiers and keys (contracts §1-2). Mirrors services/worker/src/thumbnailer/ids.py."""

from __future__ import annotations

import os
import re
import time
import uuid

RUN_ID_RE = re.compile(r"^[a-z0-9-]{3,40}$")
OUTPUT_NAME_RE = re.compile(r"^[a-z]{2}\.(webp|jpg)$")


def uuid7(now_ms: int | None = None) -> str:
    """RFC 9562 UUIDv7: 48-bit unix ms timestamp, version 7, variant 10, 74 random bits."""
    ms = now_ms if now_ms is not None else time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms & 0xFFFF_FFFF_FFFF) << 80
    value |= 0x7 << 76
    value |= ((rand >> 62) & 0xFFF) << 64
    value |= 0b10 << 62
    value |= rand & ((1 << 62) - 1)
    return str(uuid.UUID(int=value))


def parse_image_id(value: str) -> str | None:
    """Canonical lowercase UUID string, or None if `value` is not a UUID."""
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return None
    canonical = str(parsed)
    return canonical if canonical == value.lower() else None


def originals_key(image_id: str, ext: str) -> str:
    return f"uploads/{image_id}/original.{ext}"


def thumbnail_path(image_id: str, spec_version: int, output_name: str) -> str:
    return f"/t/{image_id}/v{spec_version}/{output_name}"
