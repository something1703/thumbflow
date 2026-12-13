from __future__ import annotations

import hashlib
import random
import struct
from collections.abc import Iterator
from pathlib import Path

import boto3
import pytest
from moto import mock_aws
from PIL import Image
from proof_helpers import ENV_VARS, REGION

import corpus
import loadgen
import runlib


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for k, v in ENV_VARS.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        yield


def seeded(seed: int) -> random.Random:
    return random.Random(seed)  # noqa: S311  (reproducible test data)


def digest(directory: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(directory.iterdir())}


def test_mixed_set_is_reproducible(tmp_path: Path) -> None:
    first = corpus.build_mixed(tmp_path / "a", 12, seed=7, max_mp=0.4)
    second = corpus.build_mixed(tmp_path / "b", 12, seed=7, max_mp=0.4)
    other = corpus.build_mixed(tmp_path / "c", 12, seed=8, max_mp=0.4)

    assert first == second
    assert digest(tmp_path / "a") == digest(tmp_path / "b")
    assert first != other


def test_mixed_entries_describe_the_files(tmp_path: Path) -> None:
    entries = corpus.build_mixed(tmp_path, 40, seed=15, max_mp=0.4)

    assert {e.format for e in entries} <= {"jpeg", "png", "webp"}
    assert any(e.has_gps for e in entries) and any(not e.has_gps for e in entries)
    assert any(e.orientation != 1 for e in entries)
    for entry in entries:
        path = tmp_path / entry.file
        assert path.stat().st_size == entry.bytes <= corpus.MAX_BYTES
        with Image.open(path) as image:
            assert image.size == (entry.width, entry.height)
            exif = image.getexif()
            assert (0x8825 in exif and bool(exif.get_ifd(0x8825))) is entry.has_gps
            assert exif.get(0x0112, 1) == entry.orientation
        assert entry.expected_outcome == "DONE"
        assert entry.content_type == corpus.CONTENT_TYPES[entry.format]


def test_megapixels_stay_inside_the_documented_range() -> None:
    rng = seeded(1)
    values = [corpus.pick_megapixels(rng) for _ in range(2000)]
    assert min(values) >= 0.3 and max(values) <= 24.0
    width, height = corpus.dimensions(4.0, (4, 3))
    assert abs(width * height / 1e6 - 4.0) < 0.01


def test_format_mix_is_roughly_70_15_15() -> None:
    rng = seeded(3)
    picks = [corpus.pick_format(rng) for _ in range(4000)]
    assert 0.65 < picks.count("jpeg") / 4000 < 0.75
    assert 0.11 < picks.count("png") / 4000 < 0.19
    assert 0.11 < picks.count("webp") / 4000 < 0.19


def test_pixel_bomb_is_tiny_but_declares_400_megapixels() -> None:
    data = corpus.pixel_bomb_png()
    width, height = struct.unpack(">II", data[16:24])

    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert (width, height) == (20_000, 20_000)
    assert len(data) < 2_000_000


def test_poison_set_covers_every_documented_case(tmp_path: Path) -> None:
    entries = {e.file: e for e in corpus.build_poison(tmp_path)}

    assert {e.expected_reason for e in entries.values()} == {
        "CORRUPT",
        "UNSUPPORTED_FORMAT",
        "TOO_MANY_PIXELS",
        "EMPTY",
        "TOO_LARGE",
    }
    assert entries["empty.jpg"].bytes == 0 and entries["empty.jpg"].expected_outcome == "EDGE_REJECT"
    assert entries["too-large.jpg"].bytes > corpus.MAX_BYTES
    assert entries["truncated.jpg"].expected_outcome == "REJECTED"
    assert (tmp_path / "header-only.jpg").read_bytes().startswith(b"\xff\xd8\xff")
    assert (tmp_path / "not-an-image.png").read_bytes().startswith(b"This is a text file")
    with pytest.raises(Exception), Image.open(tmp_path / "truncated.jpg") as image:  # noqa: B017  (several types)
        image.load()


def test_chaos_set_marks_every_image(tmp_path: Path) -> None:
    entries = corpus.build_chaos(tmp_path, count=5)

    assert [e.chaos for e in entries] == ["crash"] * 5
    assert all(e.expected_outcome == "DONE" for e in entries)


def test_generate_reuses_a_complete_local_copy(tmp_path: Path) -> None:
    first = corpus.generate("chaos-v1", tmp_path, 0, 15, force=False)
    stamp = (tmp_path / "chaos-v1" / "chaos-000.jpg").stat().st_mtime_ns
    again = corpus.generate("chaos-v1", tmp_path, 0, 15, force=False)

    assert first == again
    assert (tmp_path / "chaos-v1" / "chaos-000.jpg").stat().st_mtime_ns == stamp
    assert runlib.read_manifest((tmp_path / "chaos-v1" / "manifest.csv").read_text())[0].chaos == "crash"


def test_upload_puts_files_then_manifest(aws: None, tmp_path: Path) -> None:
    s3 = boto3.client("s3", region_name=REGION)
    s3.create_bucket(Bucket="runs", CreateBucketConfiguration={"LocationConstraint": REGION})
    entries = corpus.generate("chaos-v1", tmp_path, 0, 15, force=False)

    count = corpus.upload(s3, "runs", "chaos-v1", tmp_path / "chaos-v1", entries)

    keys = [o["Key"] for o in s3.list_objects_v2(Bucket="runs", Prefix="corpus/chaos-v1/")["Contents"]]
    assert count == len(entries) == len(keys) - 1
    assert "corpus/chaos-v1/manifest.csv" in keys
    assert s3.head_object(Bucket="runs", Key="corpus/chaos-v1/chaos-000.jpg")["ContentType"] == "image/jpeg"


def test_no_corpus_file_contains_the_eicar_string(tmp_path: Path) -> None:
    corpus.build_poison(tmp_path / "p")
    corpus.build_chaos(tmp_path / "c", 3)
    needle = loadgen.eicar_bytes()
    assert not any(needle in p.read_bytes() for d in ("p", "c") for p in (tmp_path / d).iterdir())
