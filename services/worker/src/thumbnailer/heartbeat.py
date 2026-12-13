"""Lease keeper: every HEARTBEAT_S extend each held message's visibility and, once claimed, its ledger lease.

The ledger lease (VISIBILITY_TIMEOUT_S - HEARTBEAT_S) is shorter than the visibility timeout, so if this
task dies the lease has always expired by the time SQS redelivers the message, and the retry can claim it.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING

from botocore.exceptions import ClientError

from thumbnailer import logging as jlog
from thumbnailer.ledger import Ledger

if TYPE_CHECKING:
    from mypy_boto3_sqs import SQSClient

log = jlog.get(__name__)


@dataclass
class Lease:
    receipt_handle: str
    message_id: str
    image_id: str | None = None
    owner: str | None = None
    lost: bool = False


class Heartbeat:
    def __init__(
        self,
        sqs: SQSClient,
        queue_url: str,
        ledger: Ledger,
        interval_s: float,
        visibility_timeout_s: int,
        frozen: threading.Event,
    ) -> None:
        self._sqs = sqs
        self._queue_url = queue_url
        self._ledger = ledger
        self._interval = interval_s
        self._visibility = visibility_timeout_s
        self._frozen = frozen  # set by the hang chaos hook: a hung process stops heartbeating too
        self._leases: dict[str, Lease] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="heartbeat", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=5)

    def track(self, receipt_handle: str, message_id: str) -> Lease:
        lease = Lease(receipt_handle=receipt_handle, message_id=message_id)
        with self._lock:
            self._leases[receipt_handle] = lease
        return lease

    def attach(self, receipt_handle: str, image_id: str, owner: str) -> None:
        with self._lock:
            lease = self._leases.get(receipt_handle)
            if lease:
                lease.image_id, lease.owner = image_id, owner

    def detach(self, receipt_handle: str) -> None:
        """The claim ended (completed, rejected or released): stop extending the ledger lease."""
        with self._lock:
            lease = self._leases.get(receipt_handle)
            if lease:
                lease.image_id = lease.owner = None

    def untrack(self, receipt_handle: str) -> None:
        with self._lock:
            self._leases.pop(receipt_handle, None)

    def held(self) -> int:
        with self._lock:
            return len(self._leases)

    def beat(self) -> None:
        if self._frozen.is_set():
            return
        with self._lock:
            leases = list(self._leases.values())
        for lease in leases:
            if lease.lost:
                continue
            try:
                self._sqs.change_message_visibility(
                    QueueUrl=self._queue_url, ReceiptHandle=lease.receipt_handle, VisibilityTimeout=self._visibility
                )
                if lease.image_id and lease.owner and not self._ledger.extend(lease.image_id, lease.owner):
                    lease.lost = True
                    log.warning("lease_lost", image_id=lease.image_id, message_id=lease.message_id)
            except ClientError as exc:
                lease.lost = True  # stale receipt handle (redelivered elsewhere): treat as lease lost
                log.warning(
                    "heartbeat_failed", message_id=lease.message_id, code=exc.response.get("Error", {}).get("Code")
                )
            except Exception:
                log.exception("heartbeat_error", message_id=lease.message_id)

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            self.beat()
