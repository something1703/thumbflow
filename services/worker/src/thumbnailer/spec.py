"""Thumbnail spec (02-contracts §3). Changing it means a new spec_version and new output paths."""

from __future__ import annotations

from dataclasses import dataclass

CACHE_CONTROL = "public, max-age=31536000, immutable"


@dataclass(frozen=True)
class Variant:
    name: str
    size: int  # sm: square edge (cover crop); others: longest edge
    crop: bool = False


@dataclass(frozen=True)
class OutputFormat:
    ext: str
    content_type: str
    quality: int


FORMATS = (OutputFormat("webp", "image/webp", 80), OutputFormat("jpg", "image/jpeg", 82))

_V1 = (Variant("sm", 160, crop=True), Variant("md", 480), Variant("lg", 1080))
SPECS: dict[int, tuple[Variant, ...]] = {1: _V1, 2: (*_V1, Variant("xl", 1600))}


def variants(spec_version: int) -> tuple[Variant, ...]:
    try:
        return SPECS[spec_version]
    except KeyError:
        raise ValueError(f"unknown spec_version {spec_version}") from None


def expected_outputs(spec_version: int) -> list[str]:
    return [f"{v.name}.{f.ext}" for v in variants(spec_version) for f in FORMATS]
