"""Image fixtures generated at test time (no binary blobs in the repo)."""

from __future__ import annotations

import io
import struct
import zlib
from pathlib import Path

from PIL import Image

GPS = {1: "N", 2: (12.0, 58.0, 30.0), 3: "E", 4: (77.0, 35.0, 40.0)}


def jpeg_with_gps(path: Path, size: tuple[int, int] = (1600, 1200), orientation: int = 1) -> Path:
    image = Image.new("RGB", size, (200, 80, 20))
    for x in range(0, size[0], 50):  # some structure so the encoders have work to do
        image.paste((20, 120, 220), (x, 0, x + 10, size[1]))
    exif = Image.Exif()
    exif[0x0112] = orientation
    exif[0x010F] = "TestCam"
    gps = exif.get_ifd(0x8825)
    gps.update(GPS)
    image.save(path, "JPEG", quality=90, exif=exif.tobytes())
    return path


def png_rgba(path: Path, size: tuple[int, int] = (900, 700)) -> Path:
    Image.new("RGBA", size, (10, 200, 90, 128)).save(path, "PNG")
    return path


def webp(path: Path, size: tuple[int, int] = (1200, 1500)) -> Path:
    Image.new("RGB", size, (90, 90, 250)).save(path, "WEBP", quality=90)
    return path


def tiny_jpeg(path: Path, size: tuple[int, int] = (100, 60)) -> Path:
    Image.new("RGB", size, (1, 2, 3)).save(path, "JPEG")
    return path


def truncated_jpeg(path: Path) -> Path:
    buffer = io.BytesIO()
    Image.new("RGB", (800, 600), (120, 30, 200)).save(buffer, "JPEG", quality=95)
    path.write_bytes(buffer.getvalue()[: len(buffer.getvalue()) // 3])
    return path


def text_as_jpg(path: Path) -> Path:
    path.write_text("this is not an image, just text renamed to .jpg\n" * 20)
    return path


def pixel_bomb_png(path: Path, width: int = 20_000, height: int = 20_000) -> Path:
    """A valid PNG header claiming width x height with almost no data: tests header-only rejection."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00" * 64)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b""))
    return path
