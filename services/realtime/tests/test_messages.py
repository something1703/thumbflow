from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from jsonschema import Draft202012Validator, ValidationError

from realtime import messages
from realtime.messages import ImageState, alarm_message, batch_message, image_message, service_message, task_message
from tests.conftest import IMG

Validate = Callable[[str, Any], None]


def item(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "image_id": IMG,
        "status": "PROCESSING",
        "t_accepted": Decimal(1000),
        "t_uploaded": Decimal(1500),
        "t_queued": Decimal(1600),
        "t_picked": Decimal(2000),
        "worker_task": "7f3a",
        "worker_arch": "arm64",
        "worker_capacity": "FARGATE_SPOT",
        "src_bytes": Decimal(4096),
        "lease_owner": "x",
    }
    base.update(over)
    return base


def state(**over: Any) -> ImageState:
    parsed = ImageState.from_item(item(**over))
    assert parsed is not None
    return parsed


def test_image_message_matches_schema(validate: Validate) -> None:
    msg = image_message(state(), ts=5)
    validate("image", msg)
    validate("message", msg)
    assert msg["stage"] == "picked"
    assert msg["t"]["scanned"] is None
    assert msg["worker"] == {"task": "7f3a", "arch": "arm64", "capacity": "FARGATE_SPOT"}
    assert msg["bytes_in"] == 4096


def test_done_and_rejected_images_match_schema(validate: Validate) -> None:
    validate(
        "image",
        image_message(state(status="DONE", t_written=Decimal(2500), t_done=Decimal(2600), bytes_out=Decimal(900))),
    )
    rejected = image_message(state(status="REJECTED", reason_code="CORRUPT", t_done=Decimal(2100)))
    validate("image", rejected)
    assert rejected["reason"] == "CORRUPT"
    assert rejected["stage"] == "done"


def test_stage_is_null_before_any_timestamp(validate: Validate) -> None:
    msg = image_message(state(status="AWAITING_UPLOAD", t_accepted=None, t_uploaded=None, t_queued=None, t_picked=None))
    validate("image", msg)
    assert msg["stage"] is None


def test_from_item_rejects_unknown_status_or_missing_id() -> None:
    assert ImageState.from_item(item(status="WEIRD")) is None
    assert ImageState.from_item(item(image_id="")) is None
    assert ImageState.from_item({}) is None


def test_non_numeric_timestamps_become_null() -> None:
    parsed = state(t_picked="soon", t_queued=True, t_uploaded=Decimal("NaN"))
    assert parsed.t["picked"] is None
    assert parsed.t["queued"] is None
    assert parsed.t["uploaded"] is None


def test_visible_change_ignores_heartbeats() -> None:
    old = state()
    heartbeat = ImageState.from_item(item(lease_expires_at=Decimal(99), updated_at="later"))
    assert heartbeat is not None
    assert not heartbeat.visible_change(old)
    assert state(t_written=Decimal(2500)).visible_change(old)
    assert state(status="DONE").visible_change(old)
    assert old.visible_change(None)


def test_batch_message_counts_and_orders_terminal_first(validate: Validate) -> None:
    states = [state(status="PROCESSING")] + [
        state(image_id=f"{IMG[:-2]}{i:02x}", status="DONE", end_to_end_ms=Decimal(100 + i)) for i in range(30)
    ]
    msg = batch_message(states, ts=9)
    assert msg is not None
    validate("batch", msg)
    assert msg["counts"] == {"done": 30, "processing": 1}
    assert len(msg["samples"]) == messages.MAX_SAMPLES
    assert all(s["status"] == "DONE" for s in msg["samples"])


def test_batch_message_is_none_when_empty() -> None:
    assert batch_message([]) is None


def test_task_service_alarm_messages_match_schema(validate: Validate) -> None:
    validate("task", task_message("7f3a", "live", "RUNNING", "RUNNING", "FARGATE_SPOT", None))
    validate("task", task_message("7f3a", "backfill", "STOPPED", "STOPPED", None, "Essential container exited"))
    validate("service", service_message("live", "SERVICE_STEADY_STATE"))
    validate("alarm", alarm_message("uc15-dev-live-dlq-not-empty", "ALARM", "Threshold Crossed"))
    validate("message", alarm_message("a", "OK", ""))


def test_schema_rejects_malformed_messages(validate: Validate) -> None:
    bad = image_message(state())
    bad["status"] = "NOPE"
    with pytest.raises(ValidationError):
        validate("image", bad)
    with pytest.raises(ValidationError):
        validate("message", {"v": 1, "type": "mystery", "ts": 1})
    with pytest.raises(ValidationError):
        validate("alarm", {**alarm_message("a", "ALARM", "r"), "extra": 1})


@given(
    status=st.sampled_from(messages.STATUSES),
    stamps=st.lists(st.one_of(st.none(), st.integers(0, 2**41)), min_size=7, max_size=7),
)
def test_any_ledger_item_yields_a_valid_image_message(status: str, stamps: list[int | None]) -> None:
    schema = json.loads((Path(__file__).resolve().parent.parent / "schemas" / "image.schema.json").read_text())
    raw = {"image_id": IMG, "status": status, **{f"t_{s}": v for s, v in zip(messages.STAGES, stamps, strict=True)}}
    parsed = ImageState.from_item(raw)
    assert parsed is not None
    Draft202012Validator(schema).validate(image_message(parsed, ts=1))
