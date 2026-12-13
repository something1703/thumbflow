"""Magic-byte format detection: the only gate before any decoder sees the bytes (02-contracts §3)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

Format = Literal["jpeg", "png", "webp"]

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def sniff_bytes(head: bytes) -> Format | None:
    if head[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if head[:8] == PNG_MAGIC:
        return "png"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return None


def sniff(path: Path) -> Format | None:
    with path.open("rb") as handle:
        return sniff_bytes(handle.read(12))
