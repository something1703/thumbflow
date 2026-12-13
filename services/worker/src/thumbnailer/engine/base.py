"""Engine protocol shared by libvips (default) and Pillow (E4 comparison)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from thumbnailer.sniff import Format
from thumbnailer.spec import Variant


@dataclass(frozen=True)
class Probe:
    format: Format
    width: int
    height: int
    orientation: int
    had_gps: bool
    has_alpha: bool

    @property
    def megapixels(self) -> float:
        return round(self.width * self.height / 1_000_000, 2)


@dataclass(frozen=True)
class Output:
    variant: str
    ext: str
    content_type: str
    data: bytes
    width: int
    height: int

    @property
    def name(self) -> str:
        return f"{self.variant}.{self.ext}"


class Engine(Protocol):
    name: str

    def probe(self, path: Path, fmt: Format) -> Probe:
        """Read the header only; raise Reject(TOO_MANY_PIXELS | CORRUPT) before decoding pixels."""

    def render(self, path: Path, probe: Probe, variants: tuple[Variant, ...]) -> list[Output]:
        """Auto-rotated, sRGB, metadata-free outputs for every variant x format; Reject(CORRUPT) on bad data."""


def fit_box(width: int, height: int, longest: int) -> tuple[int, int]:
    """Dimensions after fitting inside longest x longest without upscaling."""
    scale = min(1.0, longest / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))
