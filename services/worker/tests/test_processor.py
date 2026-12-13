"""2.5 storage and the processor against moto S3."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from tests import fixtures
from tests.harness import World, make_world
from thumbnailer.errors import ChaosCrash, ChaosHang, Reject
from thumbnailer.messages import Job
from thumbnailer.processor import Done, Rejected
from thumbnailer.spec import CACHE_CONTROL, expected_outputs
from thumbnailer.storage import Storage


@pytest.fixture
def world(aws: None, tmp_path: Path) -> World:
    return make_world(tmp_path)


def jpeg_bytes(tmp_path: Path, size: tuple[int, int] = (1600, 1200)) -> bytes:
    return fixtures.jpeg_with_gps(tmp_path / "src.jpg", size).read_bytes()


def job_for(image_id: str, key: str, version: str | None, size: int | None = None) -> Job:
    return Job(
        image_id=image_id,
        bucket="orig",
        key=key,
        version_id=version,
        etag=None,
        size=size,
        source="s3",
        event_time_ms=None,
        spec_version=1,
        key_conforms=True,
        sent_ts_ms=1,
    )


def test_download_exact_version_not_latest(world: World, tmp_path: Path) -> None:
    _, key, v1 = world.put(b"first-version")
    world.s3.put_object(Bucket="orig", Key=key, Body=b"overwritten")
    got = Storage(world.s3, "thumbs", 1000).download("orig", key, v1, tmp_path / "x")
    assert got.path.read_bytes() == b"first-version" and got.version_id == v1 and got.size == 13


@pytest.mark.parametrize(("body", "max_bytes", "code"), [(b"", 100, "EMPTY"), (b"x" * 200, 100, "TOO_LARGE")])
def test_download_rejects_empty_and_large(world: World, tmp_path: Path, body: bytes, max_bytes: int, code: str) -> None:
    _, key, ver = world.put(body)
    with pytest.raises(Reject) as info:
        Storage(world.s3, "thumbs", max_bytes).download("orig", key, ver, tmp_path / "x")
    assert info.value.code == code


def test_download_missing_version_and_key(world: World, tmp_path: Path) -> None:
    _, key, _ = world.put(b"abc")
    storage = Storage(world.s3, "thumbs", 100)
    with pytest.raises(Reject) as missing_key:
        storage.download("orig", "uploads/nope/original.jpg", None, tmp_path / "x")
    assert missing_key.value.code == "MISSING_OBJECT"
    with pytest.raises((Reject, ClientError)):
        storage.download("orig", key, "not-a-real-version", tmp_path / "y")


def test_other_s3_errors_propagate(world: World, tmp_path: Path) -> None:
    with pytest.raises(ClientError):
        Storage(world.s3, "thumbs", 100).download("no-such-bucket", "k", None, tmp_path / "x")


def test_processor_done_writes_six_outputs_with_headers(world: World, tmp_path: Path) -> None:
    data = jpeg_bytes(tmp_path)
    image_id, key, ver = world.put(data, metadata={"run-id": "e1-test"})
    result = world.processor().run(job_for(image_id, key, ver, len(data)), attempts=1, received_ms=1000)
    assert isinstance(result, Done)
    f = result.fields
    assert sorted(f["outputs"]) == sorted(expected_outputs(1))
    assert f["run_id"] == "e1-test" and f["had_gps"] is True and f["format"] == "jpeg"
    assert (f["width"], f["height"], f["engine"], f["worker_arch"]) == (1600, 1200, "vips", "arm64")
    assert f["bytes_out"] == sum(o["bytes"] for o in f["outputs"].values()) and f["queue_wait_ms"] == 999
    assert result.metrics["BytesIn"] == len(data) and result.metrics["CompressionRatio"] > 0
    head = world.s3.head_object(Bucket="thumbs", Key=f"t/{image_id}/v1/md.webp")
    assert head["ContentType"] == "image/webp" and head["CacheControl"] == CACHE_CONTROL
    assert world.s3.head_object(Bucket="thumbs", Key=f"t/{image_id}/v1/sm.jpg")["ContentType"] == "image/jpeg"
    assert not list(Path(world.settings.work_dir).iterdir())  # scratch cleaned up


@pytest.mark.parametrize(
    ("maker", "code"),
    [
        (fixtures.truncated_jpeg, "CORRUPT"),
        (fixtures.text_as_jpg, "UNSUPPORTED_FORMAT"),
        (fixtures.pixel_bomb_png, "TOO_MANY_PIXELS"),
    ],
)
def test_processor_rejections(world: World, tmp_path: Path, maker: object, code: str) -> None:
    data = maker(tmp_path / "bad").read_bytes()  # type: ignore[operator]
    image_id, key, ver = world.put(data)
    result = world.processor().run(job_for(image_id, key, ver), attempts=1, received_ms=0)
    assert isinstance(result, Rejected) and result.code == code
    assert not list(Path(world.settings.work_dir).iterdir())


def test_processor_prechecks_without_download(world: World) -> None:
    proc = world.processor(max_bytes=10)
    base = job_for("id", "uploads/x/original.jpg", "v", size=11)
    assert proc.run(base, 1, 0) == Rejected("TOO_LARGE", "11 bytes exceeds 10")
    threat = replace(base, size=1, source="guardduty", scan_status="COMPLETED", scan_result="THREATS_FOUND")
    assert isinstance(r := proc.run(threat, 1, 0), Rejected) and r.code == "MALWARE"
    skipped = replace(threat, scan_status="SKIPPED", scan_result="UNSUPPORTED")
    assert isinstance(r := proc.run(skipped, 1, 0), Rejected) and r.code == "UNSCANNABLE"


def test_processor_missing_object_is_rejected(world: World) -> None:
    result = world.processor().run(job_for("id", "uploads/missing/original.jpg", None), 1, 0)
    assert isinstance(result, Rejected) and result.code == "MISSING_OBJECT"


@pytest.mark.parametrize("chaos_on", [True, False])
def test_chaos_hooks_only_when_enabled(world: World, tmp_path: Path, chaos_on: bool) -> None:
    data = jpeg_bytes(tmp_path, (300, 200))
    image_id, key, ver = world.put(data, metadata={"chaos": "crash"})
    hang_id, hang_key, hang_ver = world.put(data, metadata={"chaos": "hang"})
    proc = world.processor(chaos=chaos_on)
    if chaos_on:
        with pytest.raises(ChaosCrash):
            proc.run(job_for(image_id, key, ver), attempts=3, received_ms=0)
        with pytest.raises(ChaosHang):
            proc.run(job_for(hang_id, hang_key, hang_ver), attempts=1, received_ms=0)
        assert isinstance(proc.run(job_for(hang_id, hang_key, hang_ver), attempts=2, received_ms=0), Done)
    else:
        assert isinstance(proc.run(job_for(image_id, key, ver), attempts=1, received_ms=0), Done)
