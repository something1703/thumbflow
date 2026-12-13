"""2.4 sniffing and engines; fixtures generated at test time."""

from __future__ import annotations

import io
import resource
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from tests import fixtures
from thumbnailer.engine.base import Engine, fit_box
from thumbnailer.engine.pillow import PillowEngine
from thumbnailer.engine.vips import VipsEngine, configure
from thumbnailer.errors import Reject
from thumbnailer.sniff import sniff, sniff_bytes
from thumbnailer.spec import FORMATS, expected_outputs, variants

MAX_PIXELS = 50_000_000
ENGINES = [VipsEngine(MAX_PIXELS), PillowEngine(MAX_PIXELS)]
configure(block_untrusted=True, concurrency=1)


def gps_in(data: bytes) -> bool:
    with Image.open(io.BytesIO(data)) as image:
        exif = image.getexif()
        return bool(exif.get_ifd(0x8825)) or bool(exif) or "exif" in image.info or "xmp" in image.info


def test_sniff_magic_bytes(tmp_path: Path) -> None:
    assert sniff(fixtures.jpeg_with_gps(tmp_path / "a.jpg", (40, 30))) == "jpeg"
    assert sniff(fixtures.png_rgba(tmp_path / "a.png", (10, 10))) == "png"
    assert sniff(fixtures.webp(tmp_path / "a.webp", (10, 10))) == "webp"
    assert sniff(fixtures.text_as_jpg(tmp_path / "t.jpg")) is None
    assert sniff_bytes(b"GIF89a....") is None
    assert sniff_bytes(b"RIFF\x00\x00\x00\x00WAVE") is None
    assert sniff_bytes(b"") is None


@pytest.mark.parametrize("engine", ENGINES, ids=lambda e: e.name)
@pytest.mark.parametrize(
    ("maker", "size"),
    [(fixtures.jpeg_with_gps, (1600, 1200)), (fixtures.png_rgba, (900, 700)), (fixtures.webp, (1200, 1500))],
)
def test_six_outputs_with_contract_dimensions(
    engine: Engine, maker: object, size: tuple[int, int], tmp_path: Path
) -> None:
    path = maker(tmp_path / "in", size)  # type: ignore[operator]
    fmt = sniff(path)
    assert fmt is not None
    probe = engine.probe(path, fmt)
    assert (probe.width, probe.height) == size
    outputs = engine.render(path, probe, variants(1))
    assert sorted(o.name for o in outputs) == sorted(expected_outputs(1))
    for out in outputs:
        expected = (160, 160) if out.variant == "sm" else fit_box(*size, 480 if out.variant == "md" else 1080)
        assert (out.width, out.height) == expected, out.name
        with Image.open(io.BytesIO(out.data)) as decoded:
            assert decoded.size == expected
            assert decoded.format == ("WEBP" if out.ext == "webp" else "JPEG")
        assert out.content_type == {f.ext: f.content_type for f in FORMATS}[out.ext]


@pytest.mark.parametrize("engine", ENGINES, ids=lambda e: e.name)
def test_gps_present_in_input_absent_in_every_output(engine: Engine, tmp_path: Path) -> None:
    path = fixtures.jpeg_with_gps(tmp_path / "gps.jpg")
    probe = engine.probe(path, "jpeg")
    assert probe.had_gps
    for out in engine.render(path, probe, variants(1)):
        assert not gps_in(out.data), f"metadata left in {out.name}"


@pytest.mark.parametrize("engine", ENGINES, ids=lambda e: e.name)
def test_orientation_6_is_rotated(engine: Engine, tmp_path: Path) -> None:
    path = fixtures.jpeg_with_gps(tmp_path / "rot.jpg", (1600, 1200), orientation=6)
    probe = engine.probe(path, "jpeg")
    assert probe.orientation == 6
    md = next(o for o in engine.render(path, probe, variants(1)) if o.name == "md.jpg")
    assert (md.width, md.height) == (360, 480)  # landscape stored, portrait displayed


@pytest.mark.parametrize("engine", ENGINES, ids=lambda e: e.name)
def test_no_upscaling_of_small_inputs(engine: Engine, tmp_path: Path) -> None:
    path = fixtures.tiny_jpeg(tmp_path / "tiny.jpg", (100, 60))
    outputs = {o.name: o for o in engine.render(path, engine.probe(path, "jpeg"), variants(2))}
    assert (outputs["lg.webp"].width, outputs["lg.webp"].height) == (100, 60)
    assert (outputs["xl.jpg"].width, outputs["xl.jpg"].height) == (100, 60)
    assert max(outputs["sm.webp"].width, outputs["sm.webp"].height) <= 160
    assert len(outputs) == 8


@pytest.mark.parametrize("engine", ENGINES, ids=lambda e: e.name)
def test_truncated_jpeg_is_corrupt(engine: Engine, tmp_path: Path) -> None:
    path = fixtures.truncated_jpeg(tmp_path / "cut.jpg")
    with pytest.raises(Reject) as info:
        engine.render(path, engine.probe(path, "jpeg"), variants(1))
    assert info.value.code == "CORRUPT"


@pytest.mark.parametrize("engine", ENGINES, ids=lambda e: e.name)
def test_garbage_after_magic_is_corrupt(engine: Engine, tmp_path: Path) -> None:
    path = tmp_path / "bad.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00garbage" * 50)
    with pytest.raises(Reject) as info:
        engine.render(path, engine.probe(path, "png"), variants(1))
    assert info.value.code == "CORRUPT"


@pytest.mark.parametrize("engine", ENGINES, ids=lambda e: e.name)
def test_pixel_bomb_rejected_from_header_without_memory_spike(engine: Engine, tmp_path: Path) -> None:
    path = fixtures.pixel_bomb_png(tmp_path / "bomb.png")
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    with pytest.raises(Reject) as info:
        engine.probe(path, "png")
    growth = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before
    growth_mb = growth / (1024 * 1024 if sys.platform == "darwin" else 1024)  # bytes on macOS, KiB on Linux
    assert info.value.code == "TOO_MANY_PIXELS"
    assert growth_mb < 50


@pytest.mark.parametrize(("block", "expected_rc"), [(True, 0), (False, 1)])
def test_untrusted_loaders_blocked(tmp_path: Path, block: bool, expected_rc: int) -> None:
    """vipsload is an untrusted loader: refused when blocked, loads in the control run."""
    code = (
        "import sys, pyvips\n"
        "from thumbnailer.engine.vips import configure\n"
        "pyvips.Image.black(8, 8).write_to_file(sys.argv[1])\n"
        f"configure({block}, 1)\n"
        "try:\n    pyvips.Image.new_from_file(sys.argv[1]).avg()\n    sys.exit(1)\n"
        "except pyvips.Error:\n    sys.exit(0)\n"
    )
    result = subprocess.run([sys.executable, "-c", code, str(tmp_path / "x.v")], check=False)
    assert result.returncode == expected_rc


def test_fit_box() -> None:
    assert fit_box(1600, 1200, 480) == (480, 360)
    assert fit_box(100, 60, 480) == (100, 60)
