"""2.6 runner: end to end against moto, retries, DLQ path, drain on SIGTERM, hang."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

from tests import fixtures
from tests.harness import World, make_world
from thumbnailer.errors import ChaosHang
from thumbnailer.messages import Job
from thumbnailer.processor import Done, Processor
from thumbnailer.runner import Result, backoff_s


@pytest.fixture
def world(aws: None, tmp_path: Path) -> World:
    return make_world(tmp_path)


def upload_event(world: World, tmp_path: Path, maker: Any = fixtures.jpeg_with_gps, **meta: str) -> str:
    data = maker(tmp_path / f"in-{time.monotonic_ns()}").read_bytes()
    image_id, key, ver = world.put(data, metadata=meta or None)
    world.send(world.s3_event(key, ver, len(data)))
    return image_id


def handle_all(world: World, runner: Any) -> None:
    for message in world.receive():
        runner.heartbeat.track(message["ReceiptHandle"], message["MessageId"])
        runner.handle(message, received_ms=int(time.time() * 1000))


def test_end_to_end_done_and_message_deleted(world: World, tmp_path: Path) -> None:
    image_id = upload_event(world, tmp_path)
    runner = world.runner()
    handle_all(world, runner)
    item = world.item(image_id)
    assert item["status"] == "DONE" and item["attempts"] == 1 and len(item["outputs"]) == 6
    assert item["end_to_end_ms"] > 0 and item["t_done"] >= item["t_picked"] and item["worker_task"] == "t1"
    assert "lease_owner" not in item and runner.heartbeat.held() == 0
    assert world.visible() == 0 and world.in_flight() == 0
    assert world.outcomes() == ["Done"]


def test_duplicate_replay_leaves_outputs_untouched(world: World, tmp_path: Path) -> None:
    image_id = upload_event(world, tmp_path)
    runner = world.runner()
    handle_all(world, runner)
    key = f"t/{image_id}/v1/md.webp"
    before = world.s3.head_object(Bucket="thumbs", Key=key)["LastModified"]
    item = world.item(image_id)
    world.send(world.s3_event(item["src_key"], item["src_version_id"], 1))  # the exact event again
    handle_all(world, runner)
    assert world.s3.head_object(Bucket="thumbs", Key=key)["LastModified"] == before
    assert world.outcomes() == ["Done", "Duplicate"] and world.visible() == 0


@pytest.mark.parametrize(
    ("maker", "code"),
    [
        (fixtures.truncated_jpeg, "CORRUPT"),
        (fixtures.text_as_jpg, "UNSUPPORTED_FORMAT"),
        (fixtures.pixel_bomb_png, "TOO_MANY_PIXELS"),
    ],
)
def test_bad_inputs_rejected_and_deleted(world: World, tmp_path: Path, maker: Any, code: str) -> None:
    image_id = upload_event(world, tmp_path, maker)
    handle_all(world, world.runner())
    item = world.item(image_id)
    assert item["status"] == "REJECTED" and item["reason_code"] == code
    assert world.outcomes() == ["Rejected"] and world.visible() == 0 and world.in_flight() == 0


def test_test_event_deleted_unknown_kept(world: World) -> None:
    world.send(json.dumps({"Service": "Amazon S3", "Event": "s3:TestEvent", "Bucket": "orig"}))
    world.send('{"hello": "world"}')
    handle_all(world, world.runner())
    assert world.outcomes() == ["Error"]  # the unknown one; the test event is not a processed image
    assert world.in_flight() == 1  # unknown left for redelivery -> DLQ


class FailingProcessor:
    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    def run(self, job: Job, attempts: int, received_ms: int) -> Done:
        raise self.exc


def test_retryable_error_backs_off_and_releases_lease(world: World, tmp_path: Path) -> None:
    image_id = upload_event(world, tmp_path)
    throttle = ClientError({"Error": {"Code": "SlowDown", "Message": "x"}}, "PutObject")
    runner = world.runner(processor=FailingProcessor(throttle))  # type: ignore[arg-type]
    handle_all(world, runner)
    item = world.item(image_id)
    assert item["status"] == "PROCESSING" and "SlowDown" in item["last_error"]
    assert item["lease_expires_at"] < time.time() * 1000  # released: the retry can claim
    assert world.in_flight() == 1 and world.outcomes() == ["Error"]


def test_unhandled_error_keeps_message_and_releases_lease(world: World, tmp_path: Path) -> None:
    image_id = upload_event(world, tmp_path)
    runner = world.runner(processor=FailingProcessor(RuntimeError("bug")))  # type: ignore[arg-type]
    handle_all(world, runner)
    assert world.item(image_id)["lease_expires_at"] < time.time() * 1000
    assert world.in_flight() == 1 and world.outcomes() == ["Error"]


def test_chaos_crash_three_receives_then_dlq(world: World, tmp_path: Path) -> None:
    image_id = upload_event(world, tmp_path, chaos="crash")
    runner = world.runner(processor=world.processor(chaos=True))
    for _ in range(3):
        msgs = world.receive()
        assert len(msgs) == 1
        runner.heartbeat.track(msgs[0]["ReceiptHandle"], msgs[0]["MessageId"])
        runner.handle(msgs[0], 0)
        world.sqs.change_message_visibility(
            QueueUrl=world.queue_url, ReceiptHandle=msgs[0]["ReceiptHandle"], VisibilityTimeout=0
        )  # simulate the visibility timeout passing
    assert world.receive() == []  # 4th receive: moved to the DLQ
    dlq = world.sqs.receive_message(QueueUrl=world.dlq_url)["Messages"]
    assert len(dlq) == 1 and world.item(image_id)["attempts"] == 3


def test_contended_claim_is_retried(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from thumbnailer.ledger import Contended

    upload_event(world, tmp_path)
    runner = world.runner()
    monkeypatch.setattr(runner.ledger, "claim", lambda *_a, **_k: Contended("race"))
    handle_all(world, runner)
    assert world.in_flight() == 1 and world.outcomes() == []


def test_lease_lost_on_complete_still_deletes(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    upload_event(world, tmp_path)
    runner = world.runner()
    monkeypatch.setattr(runner.ledger, "complete", lambda *_a, **_k: False)
    handle_all(world, runner)
    assert world.outcomes() == ["LeaseLost"] and world.in_flight() == 0


def test_backoff_schedule() -> None:
    assert [backoff_s(n) for n in (1, 2, 3, 4, 5, 9)] == [10, 20, 40, 80, 120, 120]
    assert Result.TERMINAL.value == "terminal"


class SlowProcessor:
    """Takes `delay` seconds per job and records completions; wraps the real processor."""

    def __init__(self, inner: Processor, delay: float) -> None:
        self.inner, self.delay = inner, delay
        self.started = threading.Semaphore(0)
        self.finished = 0

    def run(self, job: Job, attempts: int, received_ms: int) -> Any:
        self.started.release()
        time.sleep(self.delay)
        result = self.inner.run(job, attempts, received_ms)
        self.finished += 1
        return result


def test_sigterm_drain_finishes_in_flight_and_releases_prefetched(
    world: World, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    ids = [upload_event(world, tmp_path, lambda p: fixtures.tiny_jpeg(p, (64, 64))) for _ in range(4)]
    slow = SlowProcessor(world.processor(), delay=1.0)
    runner = world.runner(processor=slow)  # concurrency 2 -> 2 in flight + 2 prefetched
    thread = threading.Thread(target=runner.run)
    thread.start()
    assert slow.started.acquire(timeout=10) and slow.started.acquire(timeout=10)
    time.sleep(0.2)
    runner.request_stop()  # SIGTERM
    thread.join(timeout=30)
    assert not thread.is_alive()
    statuses = sorted(world.item(i).get("status", "-") for i in ids)
    assert statuses == ["-", "-", "DONE", "DONE"]  # in-flight finished; prefetched never claimed
    assert runner.counters.released == 2 and world.visible() == 2  # released immediately, not after 120 s
    assert Path(world.settings.heartbeat_file).exists()


def test_drain_grace_counts_from_sigterm_not_from_drain_start(aws: None, tmp_path: Path) -> None:
    """SIGTERM can land during a 20 s long poll; ECS kills at stopTimeout after SIGTERM, so the grace must shrink."""
    world = make_world(tmp_path, shutdown_grace_s=2)
    upload_event(world, tmp_path, lambda p: fixtures.tiny_jpeg(p, (64, 64)))
    slow = SlowProcessor(world.processor(), delay=4.0)
    runner = world.runner(processor=slow)
    thread = threading.Thread(target=runner.run)
    thread.start()
    assert slow.started.acquire(timeout=10)
    runner.request_stop()
    assert runner.stop_requested_at is not None
    runner.stop_requested_at -= 1.5  # as if the final long poll had already used 1.5 s of the 2 s grace
    t0 = time.monotonic()
    thread.join(timeout=30)
    assert not thread.is_alive()
    assert time.monotonic() - t0 < 1.5  # waited ~0.5 s (what was left), not the full 2 s from drain start
    assert slow.finished == 0  # the 4 s job was abandoned; its lease/visibility expire and it is redelivered
    deadline = time.monotonic() + 10  # let the orphaned job thread end while AWS is still mocked
    while slow.finished == 0 and time.monotonic() < deadline:
        time.sleep(0.1)


def test_hang_blocks_main_loop_and_freezes_heartbeat(world: World, tmp_path: Path) -> None:
    class Hang(Exception):
        pass

    def sleep(_: float) -> None:
        raise Hang  # stands in for "blocked forever"

    upload_event(world, tmp_path)
    proc = world.processor()
    runner = world.runner(processor=proc, sleep=sleep)
    msg = world.receive()[0]
    runner.heartbeat.track(msg["ReceiptHandle"], msg["MessageId"])
    original = proc.run

    def hanging(job: Job, attempts: int, received_ms: int) -> Any:
        raise ChaosHang("hang")

    proc.run = hanging  # type: ignore[method-assign]
    with pytest.raises(Hang):
        runner.handle(msg, 0)
    assert runner.hung.is_set() and runner.heartbeat.held() == 1  # still "held", never extended again
    runner.heartbeat.beat()  # frozen: no-op
    with pytest.raises(Hang):
        runner._hang()
    proc.run = original  # type: ignore[method-assign]


def test_run_loop_survives_receive_errors(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = world.runner(sleep=lambda _s: runner.request_stop())
    calls = {"n": 0}

    def broken(_n: int) -> list[Any]:
        calls["n"] += 1
        raise ClientError({"Error": {"Code": "InternalError", "Message": "x"}}, "ReceiveMessage")

    monkeypatch.setattr(runner, "receive", broken)
    assert runner.run() == 0 and calls["n"] == 1


def test_fault_mode_fail_all_fails_every_job_retryably(aws: None, tmp_path: Path) -> None:
    world = make_world(tmp_path, fault_mode="fail_all")
    image_id = upload_event(world, tmp_path)
    handle_all(world, world.runner())
    item = world.item(image_id)
    assert item["status"] == "PROCESSING" and "FAULT_MODE=fail_all" in item["last_error"]
    assert item["lease_expires_at"] < time.time() * 1000  # released: a healthy revision can claim it later
    assert world.in_flight() == 1 and world.outcomes() == ["Error"]


# ---------------------------------------------------------------- malware gate end to end (shape C)


def gd_upload(world: World, tmp_path: Path, status: str, result: str, ago_ms: int = 800) -> tuple[str, str]:
    data = fixtures.jpeg_with_gps(tmp_path / f"gd-{time.monotonic_ns()}").read_bytes()
    image_id, key, ver = world.put(data)
    world.send(world.guardduty_event(key, ver, status, result, ago_ms))
    return image_id, key


def metric_docs(world: World) -> list[dict[str, Any]]:
    return [json.loads(line) for line in world.metrics_out.getvalue().splitlines()]


def test_gate_clean_scan_processes_and_records_scan_latency(world: World, tmp_path: Path) -> None:
    image_id, key = gd_upload(world, tmp_path, "COMPLETED", "NO_THREATS_FOUND")
    gets = world.count_get_objects()
    handle_all(world, world.runner())
    item = world.item(image_id)
    assert item["status"] == "DONE" and item["scan_result"] == "NO_THREATS_FOUND" and len(item["outputs"]) == 6
    assert gets == [key]
    assert item["t_scanned"] > 0 and item["t_uploaded"] > 0 and item["end_to_end_ms"] > 0
    (doc,) = metric_docs(world)
    names = [m["Name"] for m in doc["_aws"]["CloudWatchMetrics"][0]["Metrics"]]
    assert doc["Outcome"] == "Done" and "ScanLatencyMs" in names and "EndToEndMs" in names
    assert doc["ScanLatencyMs"] == max(0, int(item["t_scanned"]) - int(item["t_uploaded"]))
    assert world.visible() == 0 and world.in_flight() == 0


@pytest.mark.parametrize(
    ("status", "result", "code"),
    [
        ("COMPLETED", "THREATS_FOUND", "MALWARE"),
        ("COMPLETED", "UNSUPPORTED", "UNSCANNABLE"),
        ("COMPLETED", "ACCESS_DENIED", "UNSCANNABLE"),
        ("COMPLETED", "FAILED", "UNSCANNABLE"),
        ("SKIPPED", "UNSUPPORTED", "UNSCANNABLE"),
        ("SKIPPED", "NO_THREATS_FOUND", "UNSCANNABLE"),
        ("FAILED", "FAILED", "UNSCANNABLE"),
        ("FAILED", "NO_THREATS_FOUND", "UNSCANNABLE"),
    ],
)
def test_gate_not_cleared_is_claimed_rejected_and_never_downloaded(
    world: World, tmp_path: Path, status: str, result: str, code: str
) -> None:
    image_id, _ = gd_upload(world, tmp_path, status, result)
    gets = world.count_get_objects()
    handle_all(world, world.runner())
    item = world.item(image_id)
    assert item["status"] == "REJECTED" and item["reason_code"] == code and item["scan_result"] == result
    assert item["t_scanned"] > 0 and item["attempts"] == 1 and "outputs" not in item
    assert gets == [] and world.outcomes() == ["Rejected"]
    assert world.visible() == 0 and world.in_flight() == 0, "terminal: the message is deleted"
    assert not [o["Key"] for o in world.s3.list_objects_v2(Bucket="thumbs").get("Contents", [])]


def test_gate_replayed_scan_result_is_a_duplicate(world: World, tmp_path: Path) -> None:
    image_id, key = gd_upload(world, tmp_path, "COMPLETED", "THREATS_FOUND")
    runner = world.runner()
    handle_all(world, runner)
    world.send(world.guardduty_event(key, world.item(image_id)["src_version_id"], "COMPLETED", "THREATS_FOUND"))
    handle_all(world, runner)
    assert world.outcomes() == ["Rejected", "Duplicate"] and world.visible() == 0


def test_gate_scan_result_for_awaiting_upload_item_claims_it(world: World, tmp_path: Path) -> None:
    """The upload API wrote AWAITING_UPLOAD (+ run_id, t_accepted); the scan result claims that same item."""
    image_id, _ = gd_upload(world, tmp_path, "COMPLETED", "THREATS_FOUND")
    world.table.put_item(
        Item={"image_id": image_id, "status": "AWAITING_UPLOAD", "run_id": "e9", "t_accepted": 1, "expires_at": 9}
    )
    handle_all(world, world.runner())
    item = world.item(image_id)
    assert item["status"] == "REJECTED" and item["run_id"] == "e9" and item["t_accepted"] == 1
    assert "expires_at" not in item


def test_gate_scan_latency_is_emitted_on_reject_when_upload_time_is_known(world: World, tmp_path: Path) -> None:
    """A clean scan of a corrupt file: downloaded, rejected CORRUPT, ScanLatencyMs still recorded."""
    image_id, key, ver = world.put(fixtures.truncated_jpeg(tmp_path / "bad").read_bytes())
    world.send(world.guardduty_event(key, ver, "COMPLETED", "NO_THREATS_FOUND"))
    handle_all(world, world.runner())
    item = world.item(image_id)
    assert item["status"] == "REJECTED" and item["reason_code"] == "CORRUPT"
    (doc,) = metric_docs(world)
    assert doc["Outcome"] == "Rejected" and doc["ScanLatencyMs"] >= 0
