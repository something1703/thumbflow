"""Identifiers and the originals key scheme (02-contracts §1-2)."""

from __future__ import annotations

import os
import re
import time
import uuid

# Fixed namespace for ids derived from bucket/key when an object arrives without a UUIDv7 key.
NAMESPACE_UC15 = uuid.uuid5(uuid.NAMESPACE_URL, "https://github.com/something1703/thumbflow")

KEY_RE = re.compile(r"^uploads/(?P<id>[0-9a-f-]{36})/original\.(?P<ext>jpg|png|webp)$")
RUN_ID_RE = re.compile(r"^[a-z0-9-]{3,40}$")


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


def image_id_for(bucket: str, key: str) -> tuple[str, bool]:
    """Return (image_id, key_conforms). Non-conforming keys get a stable uuid5 and are still processed."""
    match = KEY_RE.match(key)
    if match:
        try:
            return str(uuid.UUID(match["id"])), True
        except ValueError:
            pass
    return str(uuid.uuid5(NAMESPACE_UC15, f"{bucket}/{key}")), False


def originals_key(image_id: str, ext: str) -> str:
    return f"uploads/{image_id}/original.{ext}"


def thumbnail_key(image_id: str, spec_version: int, variant: str, fmt: str) -> str:
    return f"t/{image_id}/v{spec_version}/{variant}.{fmt}"


def valid_run_id(value: str | None) -> str:
    return value if value and RUN_ID_RE.match(value) else "adhoc"
