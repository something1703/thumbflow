"""WebSocket message builders (02-contracts §10). Every message is `{"v":1,"type":…,"ts":<epoch ms>, …}`.

The builders are the only producers of client-facing payloads; `schemas/*.schema.json` describe the same shapes
and the tests validate each builder against them, so the web app can rely on the schemas.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final

VERSION: Final = 1
STATUSES: Final = ("AWAITING_UPLOAD", "PROCESSING", "DONE", "REJECTED", "FAILED")
STAGES: Final = ("accepted", "uploaded", "scanned", "queued", "picked", "written", "done")
ALARM_STATES: Final = ("OK", "ALARM", "INSUFFICIENT_DATA")
MAX_SAMPLES: Final = 20

Message = dict[str, Any]


def now_ms() -> int:
    return int(time.time() * 1000)


def _int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal | float):
        try:
            return int(value)
        except (ValueError, OverflowError):  # NaN / Infinity
            return None
    return None


def _str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


@dataclass(frozen=True, slots=True)
class ImageState:
    """The slice of a ledger item (02-contracts §5) the realtime layer publishes."""

    image_id: str
    status: str
    t: dict[str, int | None]
    worker_task: str | None
    worker_arch: str | None
    worker_capacity: str | None
    reason: str | None
    bytes_in: int | None
    bytes_out: int | None
    end_to_end_ms: int | None

    @classmethod
    def from_item(cls, item: Mapping[str, Any]) -> ImageState | None:
        """Parse a deserialised ledger item; None if it lacks an id or a known status."""
        image_id = _str(item.get("image_id"))
        status = item.get("status")
        if image_id is None or status not in STATUSES:
            return None
        return cls(
            image_id=image_id,
            status=str(status),
            t={stage: _int(item.get(f"t_{stage}")) for stage in STAGES},
            worker_task=_str(item.get("worker_task")),
            worker_arch=_str(item.get("worker_arch")),
            worker_capacity=_str(item.get("worker_capacity")),
            reason=_str(item.get("reason_code")),
            bytes_in=_int(item.get("src_bytes")),
            bytes_out=_int(item.get("bytes_out")),
            end_to_end_ms=_int(item.get("end_to_end_ms")),
        )

    @property
    def stage(self) -> str | None:
        """Latest stage with a timestamp, in pipeline order."""
        reached = [s for s in STAGES if self.t[s] is not None]
        return reached[-1] if reached else None

    def visible_change(self, old: ImageState | None) -> bool:
        """True if a viewer would see a difference (heartbeats only move the lease, which is not published)."""
        return old is None or old.status != self.status or old.t != self.t


def image_message(state: ImageState, ts: int | None = None) -> Message:
    return {
        "v": VERSION,
        "type": "image",
        "ts": now_ms() if ts is None else ts,
        "id": state.image_id,
        "status": state.status,
        "stage": state.stage,
        "t": dict(state.t),
        "worker": {"task": state.worker_task, "arch": state.worker_arch, "capacity": state.worker_capacity},
        "reason": state.reason,
        "bytes_in": state.bytes_in,
        "bytes_out": state.bytes_out,
    }


def batch_message(states: Iterable[ImageState], ts: int | None = None) -> Message | None:
    """One compact summary per broadcast invocation; None when nothing changed status."""
    items = list(states)
    if not items:
        return None
    counts = Counter(s.status.lower() for s in items)
    # Terminal outcomes first: those are the dots the map animates into the sinks.
    ordered = sorted(items, key=lambda s: s.status not in ("DONE", "REJECTED", "FAILED"))
    samples = [{"id": s.image_id, "status": s.status, "e2e_ms": s.end_to_end_ms} for s in ordered[:MAX_SAMPLES]]
    return {
        "v": VERSION,
        "type": "batch",
        "ts": now_ms() if ts is None else ts,
        "counts": dict(sorted(counts.items())),
        "samples": samples,
    }


def task_message(
    task: str,
    lane: str,
    last: str,
    desired: str,
    capacity: str | None,
    stopped_reason: str | None,
    ts: int | None = None,
) -> Message:
    return {
        "v": VERSION,
        "type": "task",
        "ts": now_ms() if ts is None else ts,
        "task": task,
        "lane": lane,
        "last": last,
        "desired": desired,
        "capacity": capacity,
        "stopped_reason": stopped_reason,
    }


def service_message(lane: str, event: str, ts: int | None = None) -> Message:
    return {"v": VERSION, "type": "service", "ts": now_ms() if ts is None else ts, "lane": lane, "event": event}


def alarm_message(name: str, state: str, reason: str, ts: int | None = None) -> Message:
    return {
        "v": VERSION,
        "type": "alarm",
        "ts": now_ms() if ts is None else ts,
        "name": name,
        "state": state,
        "reason": reason,
    }
