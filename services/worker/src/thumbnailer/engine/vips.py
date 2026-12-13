"""libvips engine (ADR-002): shrink-on-load thumbnail, untrusted loaders blocked, all metadata stripped."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pyvips

from thumbnailer.engine.base import Output, Probe
from thumbnailer.errors import Reject
from thumbnailer.sniff import Format
from thumbnailer.spec import FORMATS, Variant

GPS_PREFIX = "exif-ifd3-"  # libvips names GPS IFD tags exif-ifd3-*


def configure(block_untrusted: bool, concurrency: int) -> None:
    if block_untrusted:
        pyvips.block_untrusted_set(True)
    if hasattr(pyvips, "concurrency_set"):
        pyvips.concurrency_set(concurrency)
    pyvips.cache_set_max(0)  # every image is seen once; caching only costs memory


class VipsEngine:
    name = "vips"

    def __init__(self, max_pixels: int) -> None:
        self._max_pixels = max_pixels

    def probe(self, path: Path, fmt: Format) -> Probe:
        try:
            image: Any = pyvips.Image.new_from_file(str(path), access="sequential")
            width, height = int(image.width), int(image.height)
            fields = set(image.get_fields())
            orientation = int(image.get("orientation")) if "orientation" in fields else 1
        except pyvips.Error as exc:
            raise Reject("CORRUPT", f"header unreadable: {str(exc).strip()[:300]}") from exc
        if width * height > self._max_pixels:
            raise Reject("TOO_MANY_PIXELS", f"{width}x{height} exceeds {self._max_pixels} pixels")
        return Probe(
            format=fmt,
            width=width,
            height=height,
            orientation=orientation,
            had_gps=any(f.startswith(GPS_PREFIX) for f in fields),
            has_alpha=bool(image.hasalpha()),
        )

    def render(self, path: Path, probe: Probe, variants: tuple[Variant, ...]) -> list[Output]:
        outputs: list[Output] = []
        try:
            for variant in variants:
                thumb: Any = pyvips.Image.thumbnail(
                    str(path),
                    variant.size,
                    height=variant.size,
                    size="down",
                    crop="attention" if variant.crop else "none",
                    fail_on="error",
                ).copy_memory()  # decode once; both encoders then read pixels from memory
                if thumb.interpretation != "srgb" or thumb.format != "uchar":
                    thumb = thumb.colourspace("srgb")  # CMYK, grey, 16-bit -> 8-bit sRGB
                for fmt in FORMATS:
                    if fmt.ext == "webp":
                        data = thumb.webpsave_buffer(Q=fmt.quality, keep="none", effort=4)
                    else:
                        flat = thumb.flatten(background=[255, 255, 255]) if thumb.hasalpha() else thumb
                        data = flat.jpegsave_buffer(Q=fmt.quality, interlace=True, optimize_coding=True, keep="none")
                    outputs.append(
                        Output(
                            variant=variant.name,
                            ext=fmt.ext,
                            content_type=fmt.content_type,
                            data=bytes(data),
                            width=int(thumb.width),
                            height=int(thumb.height),
                        )
                    )
        except pyvips.Error as exc:
            raise Reject("CORRUPT", f"decode failed: {str(exc).strip()[:300]}") from exc
        return outputs
