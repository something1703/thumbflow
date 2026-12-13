"""Pillow engine: same behaviour as libvips, kept for the E4 engine comparison (IMAGE_ENGINE=pillow)."""

from __future__ import annotations

import contextlib
import io
import warnings
from pathlib import Path

from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

from thumbnailer.engine.base import Output, Probe
from thumbnailer.errors import Reject
from thumbnailer.sniff import Format
from thumbnailer.spec import FORMATS, Variant

GPS_IFD = 0x8825
ORIENTATION = 0x0112
PIL_FORMATS = {"jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}


class PillowEngine:
    name = "pillow"

    def __init__(self, max_pixels: int) -> None:
        self._max_pixels = max_pixels

    def _open(self, path: Path, fmt: Format) -> Image.Image:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            Image.MAX_IMAGE_PIXELS = None  # we enforce MAX_PIXELS ourselves, from the header
            try:
                return Image.open(path, formats=[PIL_FORMATS[fmt]])
            except (UnidentifiedImageError, OSError, SyntaxError) as exc:
                raise Reject("CORRUPT", f"header unreadable: {exc}") from exc

    def probe(self, path: Path, fmt: Format) -> Probe:
        with self._open(path, fmt) as image:
            width, height = image.size
            if width * height > self._max_pixels:
                raise Reject("TOO_MANY_PIXELS", f"{width}x{height} exceeds {self._max_pixels} pixels")
            exif = image.getexif()
            return Probe(
                format=fmt,
                width=width,
                height=height,
                orientation=int(exif.get(ORIENTATION, 1)),
                had_gps=bool(exif.get_ifd(GPS_IFD)),
                has_alpha=image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info,
            )

    def render(self, path: Path, probe: Probe, variants: tuple[Variant, ...]) -> list[Output]:
        with self._open(path, probe.format) as image:
            try:
                image.load()
                upright = ImageOps.exif_transpose(image)
            except (OSError, SyntaxError, ValueError) as exc:
                raise Reject("CORRUPT", f"decode failed: {exc}") from exc
            icc = image.info.get("icc_profile")
        base = upright.convert("RGBA" if probe.has_alpha else "RGB")
        if icc:
            with contextlib.suppress(ImageCms.PyCMSError):  # unusable embedded profile: keep pixels as they are
                base = (
                    ImageCms.profileToProfile(
                        base, io.BytesIO(icc), ImageCms.createProfile("sRGB"), outputMode=base.mode
                    )
                    or base
                )
        outputs: list[Output] = []
        for variant in variants:
            if variant.crop:
                edge = min(variant.size, base.width, base.height)
                thumb = ImageOps.fit(base, (edge, edge), Image.Resampling.LANCZOS)
            else:
                thumb = base.copy()
                thumb.thumbnail((variant.size, variant.size), Image.Resampling.LANCZOS)
            for fmt in FORMATS:
                buffer = io.BytesIO()
                if fmt.ext == "webp":
                    thumb.save(buffer, "WEBP", quality=fmt.quality, method=4)
                else:
                    flat = thumb
                    if thumb.mode == "RGBA":
                        flat = Image.new("RGB", thumb.size, (255, 255, 255))
                        flat.paste(thumb, mask=thumb.getchannel("A"))
                    flat.save(buffer, "JPEG", quality=fmt.quality, progressive=True, optimize=True)
                outputs.append(
                    Output(
                        variant=variant.name,
                        ext=fmt.ext,
                        content_type=fmt.content_type,
                        data=buffer.getvalue(),
                        width=thumb.width,
                        height=thumb.height,
                    )
                )
        return outputs
