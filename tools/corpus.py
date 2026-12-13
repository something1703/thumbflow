"""`make corpus`: generate the experiment corpora with a fixed seed and upload them (05-experiments.md s2).

Sets (never committed; local copies in the git-ignored `corpus/`, uploads to runs bucket `corpus/<set>/`):
  mixed-v1   synthetic photos, 0.3-24 MP, JPEG 70 % / PNG 15 % / WebP 15 %,
             ~30 % with EXIF GPS, ~10 % with orientation != 1
  poison-v1  inputs the worker must reject with a reason, plus two the upload edge must refuse
  chaos-v1   valid images carrying chaos=crash (honoured only when CHAOS_HOOKS=on)
The EICAR test file is NOT part of any set: loadgen builds it in memory at upload time.

Usage: python tools/corpus.py --env dev --set mixed-v1|poison-v1|chaos-v1|all [--count 2000] [--seed 15]
       [--out corpus] [--no-upload] [--force]
"""

from __future__ import annotations

import argparse
import io
import math
import random
import struct
import sys
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from runlib import ROOT, CorpusEntry, log, put_bytes, read_manifest, resolve_targets, write_manifest

if TYPE_CHECKING:
    from PIL import Image

SETS = ("mixed-v1", "poison-v1", "chaos-v1")
DEFAULT_SEED = 15
MAX_BYTES = 15 * 1024 * 1024
CONTENT_TYPES = {"jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
EXTENSIONS = {"jpeg": "jpg", "png": "png", "webp": "webp"}
# Larger PNG/WebP would exceed MAX_BYTES or take minutes to encode; JPEG covers the full 0.3-24 MP range.
MAX_MP_BY_FORMAT = {"jpeg": 24.0, "png": 4.0, "webp": 12.0}
ASPECTS = ((4, 3), (3, 2), (16, 9), (1, 1), (3, 4), (2, 3))
GPS_EXIF = {1: "N", 2: (12.0, 58.0, 30.0), 3: "E", 4: (77.0, 35.0, 40.0)}


def pick_format(rng: random.Random) -> str:
    roll = rng.random()
    return "jpeg" if roll < 0.70 else "png" if roll < 0.85 else "webp"


def pick_megapixels(rng: random.Random, cap: float = 24.0) -> float:
    """Log-normal around 2 MP (median), clipped to 0.3..cap (long tail towards phone-camera sizes)."""
    return float(min(max(rng.lognormvariate(math.log(2.0), 1.0), 0.3), cap))


def dimensions(mp: float, aspect: tuple[int, int]) -> tuple[int, int]:
    ratio = aspect[0] / aspect[1]
    width = max(16, round(math.sqrt(mp * 1_000_000 * ratio)))
    height = max(16, round(width / ratio))
    return width, height


def make_image(rng: random.Random, width: int, height: int) -> Image.Image:
    """Photo-like blobs (low-res noise scaled up) plus shapes: compresses well, looks varied."""
    from PIL import Image, ImageDraw

    cell = 24
    small = (max(4, width // cell), max(4, height // cell))
    base = Image.frombytes("RGB", small, rng.randbytes(small[0] * small[1] * 3))
    image = base.resize((width, height), Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(image)
    for _ in range(6):
        x0, y0 = rng.randrange(width), rng.randrange(height)
        x1, y1 = (
            min(width, x0 + rng.randrange(8, max(9, width // 3))),
            min(height, y0 + rng.randrange(8, max(9, height // 3))),
        )
        colour = (rng.randrange(256), rng.randrange(256), rng.randrange(256))
        if rng.random() < 0.5:
            draw.ellipse((x0, y0, x1, y1), fill=colour)
        else:
            draw.rectangle((x0, y0, x1, y1), fill=colour)
    return image


def exif_bytes(has_gps: bool, orientation: int) -> bytes:
    from PIL import Image

    exif = Image.Exif()
    exif[0x010F] = "UC15-Corpus"
    exif[0x0110] = "synthetic"
    if orientation != 1:
        exif[0x0112] = orientation
    if has_gps:
        exif.get_ifd(0x8825).update(GPS_EXIF)
    return bytes(exif.tobytes())


def encode(image: Image.Image, fmt: str, exif: bytes, quality: int = 85) -> bytes:
    buffer = io.BytesIO()
    if fmt == "jpeg":
        image.save(buffer, "JPEG", quality=quality, exif=exif)
    elif fmt == "png":
        image.save(buffer, "PNG", exif=exif, compress_level=3)
    else:
        image.save(buffer, "WEBP", quality=quality, exif=exif, method=2)
    return buffer.getvalue()


def encode_within_limit(image: Image.Image, fmt: str, exif: bytes) -> tuple[bytes, tuple[int, int]]:
    """Encode; while the file exceeds MAX_BYTES shrink the pixel count (valid corpus files must pass)."""
    from PIL import Image as PILImage

    current = image
    while True:
        data = encode(current, fmt, exif)
        if len(data) <= MAX_BYTES or min(current.size) < 64:
            return data, current.size
        current = current.resize(
            (current.width * 7 // 10, current.height * 7 // 10), PILImage.Resampling.BICUBIC
        )


def write_entry(directory: Path, name: str, data: bytes) -> None:
    (directory / name).write_bytes(data)


def build_mixed(
    directory: Path, count: int, seed: int = DEFAULT_SEED, max_mp: float = 24.0
) -> list[CorpusEntry]:
    """`count` valid photos; one seeded generator makes every choice, so reruns are byte-identical."""
    rng = random.Random(seed)  # noqa: S311  (reproducible test data, not security)
    directory.mkdir(parents=True, exist_ok=True)
    entries: list[CorpusEntry] = []
    for index in range(count):
        fmt = pick_format(rng)
        mp = pick_megapixels(rng, min(max_mp, MAX_MP_BY_FORMAT[fmt]))
        width, height = dimensions(mp, rng.choice(ASPECTS))
        has_gps = rng.random() < 0.30
        orientation = rng.choice((2, 3, 4, 5, 6, 7, 8)) if rng.random() < 0.10 else 1
        image = make_image(rng, width, height)
        data, (w, h) = encode_within_limit(image, fmt, exif_bytes(has_gps, orientation))
        name = f"mixed-{index:05d}.{EXTENSIONS[fmt]}"
        write_entry(directory, name, data)
        entries.append(
            CorpusEntry(
                name, fmt, CONTENT_TYPES[fmt], w, h, w * h / 1e6, len(data), has_gps, orientation, "DONE"
            )
        )
    return entries


def pixel_bomb_png(width: int = 20_000, height: int = 20_000) -> bytes:
    """A valid single-colour 8-bit greyscale PNG of width x height pixels that is only a few hundred KB.

    Streamed through zlib row by row, so building it never holds the decoded image in memory.
    """

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))
        )

    row = b"\x00" * (width + 1)  # filter byte 0 + zeros
    compressor = zlib.compressobj(9)
    parts = [compressor.compress(row) for _ in range(height)]
    parts.append(compressor.flush())
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", b"".join(parts)) + chunk(b"IEND", b"")


def build_poison(directory: Path, seed: int = DEFAULT_SEED) -> list[CorpusEntry]:
    rng = random.Random(seed)  # noqa: S311
    directory.mkdir(parents=True, exist_ok=True)
    photo = make_image(rng, 1600, 1200)
    jpeg = encode(photo, "jpeg", exif_bytes(False, 1))
    webp = bytearray(encode(photo, "webp", b""))
    for i in range(64, min(len(webp), 400)):  # keep the RIFF/VP8 headers, destroy the bitstream
        webp[i] = 0xFF
    bomb = pixel_bomb_png()
    padded = jpeg + b"\x00" * (MAX_BYTES + 1 - len(jpeg))
    cases: list[tuple[str, str, bytes, str, str]] = [
        ("truncated.jpg", "jpeg", jpeg[: len(jpeg) * 4 // 10], "REJECTED", "CORRUPT"),
        ("header-only.jpg", "jpeg", jpeg[:200], "REJECTED", "CORRUPT"),
        ("random-bytes.jpg", "jpeg", rng.randbytes(4096), "REJECTED", "UNSUPPORTED_FORMAT"),
        ("pixel-bomb.png", "png", bomb, "REJECTED", "TOO_MANY_PIXELS"),
        ("corrupt-chunk.webp", "webp", bytes(webp), "REJECTED", "CORRUPT"),
        (
            "not-an-image.png",
            "png",
            b"This is a text file renamed to .png\n" * 20,
            "REJECTED",
            "UNSUPPORTED_FORMAT",
        ),
        ("empty.jpg", "jpeg", b"", "EDGE_REJECT", "EMPTY"),
        ("too-large.jpg", "jpeg", padded, "EDGE_REJECT", "TOO_LARGE"),
    ]
    entries: list[CorpusEntry] = []
    for name, fmt, data, outcome, reason in cases:
        write_entry(directory, name, data)
        width, height = (20_000, 20_000) if name == "pixel-bomb.png" else (1600, 1200)
        entries.append(
            CorpusEntry(
                name,
                fmt,
                CONTENT_TYPES[fmt],
                width,
                height,
                width * height / 1e6,
                len(data),
                False,
                1,
                outcome,
                reason,
            )
        )
    return entries


def build_chaos(directory: Path, count: int = 20, seed: int = DEFAULT_SEED) -> list[CorpusEntry]:
    rng = random.Random(seed)  # noqa: S311
    directory.mkdir(parents=True, exist_ok=True)
    entries: list[CorpusEntry] = []
    for index in range(count):
        data = encode(make_image(rng, 800, 600), "jpeg", exif_bytes(False, 1))
        name = f"chaos-{index:03d}.jpg"
        write_entry(directory, name, data)
        entries.append(
            CorpusEntry(
                name, "jpeg", "image/jpeg", 800, 600, 0.48, len(data), False, 1, "DONE", chaos="crash"
            )
        )
    return entries


def generate(name: str, root: Path, count: int, seed: int, force: bool) -> list[CorpusEntry]:
    """Build one set under root/<name>/ (reuse an existing complete local copy unless force)."""
    directory = root / name
    manifest = directory / "manifest.csv"
    if manifest.exists() and not force:
        log("corpus", f"{name}: reusing {directory} (use --force to regenerate)")
        return read_manifest(manifest.read_text())
    builders: dict[str, Callable[[], list[CorpusEntry]]] = {
        "mixed-v1": lambda: build_mixed(directory, count, seed),
        "poison-v1": lambda: build_poison(directory, seed),
        "chaos-v1": lambda: build_chaos(directory, seed=seed),
    }
    log("corpus", f"{name}: generating (seed {seed})")
    entries = builders[name]()
    manifest.write_text(write_manifest(entries))
    return entries


def upload(s3: Any, bucket: str, name: str, directory: Path, entries: list[CorpusEntry]) -> int:
    """Upload a set to corpus/<name>/ (manifest last, so a visible manifest means a complete set)."""
    for entry in entries:
        put_bytes(
            s3,
            bucket,
            f"corpus/{name}/{entry.file}",
            (directory / entry.file).read_bytes(),
            entry.content_type,
        )
    put_bytes(
        s3, bucket, f"corpus/{name}/manifest.csv", (directory / "manifest.csv").read_bytes(), "text/csv"
    )
    return len(entries)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--env", default="dev")
    parser.add_argument("--set", dest="which", default="all", choices=[*SETS, "all"])
    parser.add_argument("--count", type=int, default=2000, help="images in mixed-v1")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", type=Path, default=ROOT / "corpus")
    parser.add_argument("--no-upload", action="store_true")
    parser.add_argument("--force", action="store_true", help="regenerate even if a local copy exists")
    args = parser.parse_args(argv)

    names = SETS if args.which == "all" else (args.which,)
    built = {name: generate(name, args.out, args.count, args.seed, args.force) for name in names}
    if not args.no_upload:
        import boto3

        bucket = resolve_targets(args.env).runs_bucket
        s3 = boto3.client("s3")
        for name, entries in built.items():
            log("corpus", f"{name}: uploading {len(entries)} files to s3://{bucket}/corpus/{name}/")
            upload(s3, bucket, name, args.out / name, entries)
    for name, entries in built.items():
        total = sum(e.bytes for e in entries)
        sys.stdout.write(f"{name}: {len(entries)} files, {total / 1e6:.1f} MB\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
