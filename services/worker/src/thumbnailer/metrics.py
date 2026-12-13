"""CloudWatch Embedded Metric Format (02-contracts §8).

One EMF document per processed message, written as a single stdout line. The awslogs driver ships it
to CloudWatch Logs, which extracts the metrics. Writing never raises: metrics must not break work.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from typing import IO, Literal

Outcome = Literal["Done", "Rejected", "Duplicate", "Error", "LeaseLost"]
OUTCOMES: tuple[Outcome, ...] = ("Done", "Rejected", "Duplicate", "Error", "LeaseLost")

UNITS: dict[str, str] = {
    "Processed": "Count",
    "ProcessingMs": "Milliseconds",
    "QueueWaitMs": "Milliseconds",
    "EndToEndMs": "Milliseconds",
    "BytesIn": "Bytes",
    "BytesOut": "Bytes",
    "CompressionRatio": "None",
    "ScanLatencyMs": "Milliseconds",
}


class Metrics:
    def __init__(self, namespace: str, lane: str, stream: IO[str] | None = None) -> None:
        self._namespace = namespace
        self._lane = lane
        self._stream = stream if stream is not None else sys.stdout
        self._lock = threading.Lock()

    def document(self, outcome: Outcome, values: dict[str, float], now_ms: int | None = None) -> dict[str, object]:
        unknown = set(values) - set(UNITS)
        if unknown:
            raise ValueError(f"metric names not in the contract: {sorted(unknown)}")
        series = {"Processed": 1.0, **{k: float(v) for k, v in values.items()}}
        return {
            "_aws": {
                "Timestamp": now_ms if now_ms is not None else int(time.time() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": self._namespace,
                        "Dimensions": [["Lane"], ["Lane", "Outcome"]],
                        "Metrics": [{"Name": name, "Unit": UNITS[name]} for name in series],
                    }
                ],
            },
            "Lane": self._lane,
            "Outcome": outcome,
            **series,
        }

    def emit(self, outcome: Outcome, values: dict[str, float] | None = None) -> None:
        try:
            line = json.dumps(self.document(outcome, values or {}), separators=(",", ":"))
            with self._lock:
                self._stream.write(line + "\n")
                self._stream.flush()
        except Exception:  # noqa: S110 - a metrics failure must never fail the job
            pass
