"""Receive loop: thread pool, deletes, retries, task protection, SIGTERM drain and the health heartbeat.

A message is deleted only after every job in it reached a terminal state (Done, Rejected, Duplicate).
Retryable failures back the message off; anything else is left alone so SQS redelivers it and, after
maxReceiveCount, moves it to the DLQ.
"""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from thumbnailer import logging as jlog
from thumbnailer.errors import ChaosHang, Retryable, is_retryable
from thumbnailer.heartbeat import Heartbeat
from thumbnailer.ledger import Claimed, Contended, Duplicate, Ledger, now_ms, num
from thumbnailer.messages import Job, TestEvent, Unknown, parse, with_delivery
from thumbnailer.metrics import Metrics
from thumbnailer.processor import Done, Processor
from thumbnailer.protection import TaskProtection

if TYPE_CHECKING:
    from mypy_boto3_sqs import SQSClient
    from mypy_boto3_sqs.type_defs import MessageTypeDef

    from thumbnailer.config import Settings

log = jlog.get(__name__)


def _scan_latency_ms(job: Job, claim: Claimed, fields: dict[str, Any]) -> int | None:
    """Gate on: `t_uploaded` -> `t_scanned` (02-contracts §8). None when either end is unknown."""
    if job.source != "guardduty":
        return None
    t_scanned = claim.item.get("t_scanned")
    t_uploaded = claim.item.get("t_uploaded", fields.get("t_uploaded"))
    if t_scanned is None or t_uploaded is None:
        return None
    return max(0, num(t_scanned) - num(t_uploaded))  # LastModified has 1 s resolution


class Result(Enum):
    TERMINAL = "terminal"  # delete the message
    RETRY = "retry"  # back off visibility, keep the message


def backoff_s(receive_count: int) -> int:
    """02-contracts §6: min(10 x 2^(receive_count-1), 120)."""
    return int(min(10 * 2 ** max(0, receive_count - 1), 120))


@dataclass
class Counters:
    received: int = 0
    completed: int = 0
    released: int = 0


class Runner:
    def __init__(
        self,
        settings: Settings,
        sqs: SQSClient,
        ledger: Ledger,
        processor: Processor,
        metrics: Metrics,
        protection: TaskProtection,
        task_id: str,
        sleep: Any = time.sleep,
    ) -> None:
        self.s = settings
        self.sqs = sqs
        self.ledger = ledger
        self.processor = processor
        self.metrics = metrics
        self.protection = protection
        self.task_id = task_id
        self.stopping = threading.Event()
        self.stop_requested_at: float | None = None
        self.hung = threading.Event()
        self.heartbeat = Heartbeat(
            sqs, settings.queue_url, ledger, settings.heartbeat_s, settings.visibility_timeout_s, self.hung
        )
        self.counters = Counters()
        self.abandoned = 0  # jobs still running when the drain budget ran out (see __main__)
        self._sleep = sleep
        self._heartbeat_file = Path(settings.heartbeat_file)

    # ---------------------------------------------------------------- loop
    def request_stop(self, *_: object) -> None:
        if not self.stopping.is_set():
            self.stop_requested_at = time.monotonic()
            log.info("stop_requested")
        self.stopping.set()

    def touch(self) -> None:
        self._heartbeat_file.touch()

    def receive(self, max_messages: int) -> list[MessageTypeDef]:
        response = self.sqs.receive_message(
            QueueUrl=self.s.queue_url,
            MaxNumberOfMessages=max_messages,
            WaitTimeSeconds=self.s.receive_wait_s,
            VisibilityTimeout=self.s.visibility_timeout_s,
            MessageSystemAttributeNames=["ApproximateReceiveCount", "SentTimestamp"],
            MessageAttributeNames=["All"],
        )
        return list(response.get("Messages", []))

    def run(self) -> int:
        self.heartbeat.start()
        capacity = self.s.worker_concurrency * 2  # in flight + a small prefetch the heartbeat also covers
        futures: dict[Future[None], MessageTypeDef] = {}
        # Not a `with` block: its exit waits for every running job, which would outlive the drain budget.
        pool = ThreadPoolExecutor(max_workers=self.s.worker_concurrency, thread_name_prefix="job")
        try:
            while not self.stopping.is_set():
                if self.hung.is_set():
                    self._hang()
                self.touch()
                futures = {f: m for f, m in futures.items() if not f.done()}
                free = capacity - len(futures)
                if free <= 0:
                    wait(list(futures), timeout=1.0, return_when=FIRST_COMPLETED)
                    continue
                try:
                    messages = self.receive(min(self.s.receive_batch, free))
                except Exception as exc:
                    log.exception("receive_failed", retryable=is_retryable(exc))
                    self._sleep(2.0)
                    continue
                self.protection.on_receive(len(messages), in_flight=len(futures))
                received_ms = now_ms()
                for message in messages:
                    self.counters.received += 1
                    self.heartbeat.track(message["ReceiptHandle"], message["MessageId"])
                    if self.stopping.is_set():  # arrived during the final long poll
                        self.release(message)
                        continue
                    futures[pool.submit(self.handle, message, received_ms)] = message
            self.drain(futures)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        return 0

    def _hang(self) -> None:
        """Chaos `hang`: stop making progress (no heartbeat file, no lease extensions) until ECS kills us."""
        log.warning("chaos_hang_main_loop_blocked")
        while True:
            self._sleep(3600)

    def drain(self, futures: dict[Future[None], MessageTypeDef]) -> None:
        started = time.monotonic()
        pending = [(f, m) for f, m in futures.items() if not f.done()]
        released = 0
        for future, message in pending:
            if future.cancel():  # received but not started: give it back immediately
                self.release(message)
                released += 1
        running = [f for f, _ in pending if not f.cancelled()]
        # The grace period counts from SIGTERM, not from here: the main loop may first finish a long poll of up to
        # RECEIVE_WAIT_S, and ECS sends SIGKILL stopTimeout seconds after SIGTERM regardless.
        since_stop = time.monotonic() - self.stop_requested_at if self.stop_requested_at is not None else 0.0
        budget = max(0.0, self.s.shutdown_grace_s - since_stop)
        log.info(
            "drain_started",
            in_flight=len(running),
            released=released,
            grace_s=round(budget, 1),
            since_stop_s=round(since_stop, 1),
        )
        _, not_done = wait(running, timeout=budget)
        self.abandoned = len(not_done)
        self.protection.release()
        self.heartbeat.stop()
        log.info(
            "drain_completed",
            in_flight_completed=len(running) - len(not_done),
            released=released,
            abandoned=len(not_done),
            seconds=round(time.monotonic() - started, 1),
            received_total=self.counters.received,
            completed_total=self.counters.completed,
        )

    def release(self, message: MessageTypeDef) -> None:
        try:
            self.sqs.change_message_visibility(
                QueueUrl=self.s.queue_url, ReceiptHandle=message["ReceiptHandle"], VisibilityTimeout=0
            )
            self.counters.released += 1
        except Exception:
            log.exception("release_failed", message_id=message["MessageId"])
        finally:
            self.heartbeat.untrack(message["ReceiptHandle"])

    # ---------------------------------------------------------------- one message
    def handle(self, message: MessageTypeDef, received_ms: int) -> None:
        handle = message["ReceiptHandle"]
        attributes = message.get("Attributes", {})
        receive_count = int(attributes.get("ApproximateReceiveCount", "1"))
        sent = attributes.get("SentTimestamp")
        with jlog.bind(message_id=message["MessageId"], lane=self.s.lane):
            try:
                parsed = parse(message.get("Body", ""), self.s.spec_version)
                if isinstance(parsed, TestEvent):
                    self._delete(handle)
                    log.info("s3_test_event_deleted", bucket=parsed.bucket)
                    return
                if isinstance(parsed, Unknown):
                    log.error("unknown_message", reason=parsed.reason, receive_count=receive_count)
                    self.metrics.emit("Error")
                    return  # never silently delete: let it reach the DLQ
                jobs = [
                    with_delivery(
                        j,
                        lane=self.s.lane,
                        message_id=message["MessageId"],
                        receipt_handle=handle,
                        receive_count=receive_count,
                        sent_ts_ms=int(sent) if sent else None,
                    )
                    for j in parsed
                ]
                results = [self.handle_job(job, received_ms) for job in jobs]
                if all(r is Result.TERMINAL for r in results):
                    self._delete(handle)
                    self.counters.completed += 1
                else:
                    delay = backoff_s(receive_count)
                    self.sqs.change_message_visibility(
                        QueueUrl=self.s.queue_url, ReceiptHandle=handle, VisibilityTimeout=delay
                    )
                    log.info("retry_scheduled", visibility_s=delay, receive_count=receive_count)
            except ChaosHang:
                self.hung.set()
                log.warning("chaos_hang", receive_count=receive_count)
                while True:  # this job never finishes, like a wedged process
                    self._sleep(3600)
            except Exception:
                log.exception("unhandled_error", receive_count=receive_count)
                self.metrics.emit("Error")
            finally:
                if not self.hung.is_set():
                    self.heartbeat.untrack(handle)

    def _delete(self, receipt_handle: str) -> None:
        self.sqs.delete_message(QueueUrl=self.s.queue_url, ReceiptHandle=receipt_handle)

    def handle_job(self, job: Job, received_ms: int) -> Result:
        with jlog.bind(image_id=job.image_id):
            if not job.key_conforms:
                log.warning("key_not_conforming", key=job.key)
            owner = f"{self.task_id}/{uuid.uuid4().hex[:8]}"
            claim = self.ledger.claim(job, owner)
            if isinstance(claim, Duplicate):
                log.info("duplicate", reason=claim.reason)
                self.metrics.emit("Duplicate")
                return Result.TERMINAL
            if isinstance(claim, Contended):
                log.info("claim_contended", reason=claim.reason)
                return Result.RETRY
            assert isinstance(claim, Claimed)  # noqa: S101 - narrows the union for mypy
            self.heartbeat.attach(job.receipt_handle, job.image_id, owner)
            log.info("claimed", attempts=claim.attempts, source=job.source, version_id=job.version_id)
            try:
                if self.s.fault_mode == "fail_all":
                    raise Retryable("FAULT_MODE=fail_all (rollback rehearsal image)")
                outcome = self.processor.run(job, claim.attempts, received_ms)
            except ChaosHang:
                raise
            except Exception as exc:
                self.heartbeat.detach(job.receipt_handle)
                # Expire our lease either way, so the redelivered message can claim (never "Duplicate" of itself).
                released = self._safe_release_lease(job.image_id, owner, f"{type(exc).__name__}: {exc}")
                if is_retryable(exc):
                    log.warning("retryable_error", error=f"{type(exc).__name__}: {exc}", lease_released=released)
                    self.metrics.emit("Error")
                    return Result.RETRY
                raise
            self.heartbeat.detach(job.receipt_handle)
            return self._finish(job, owner, claim, outcome)

    def _safe_release_lease(self, image_id: str, owner: str, error: str) -> bool:
        try:
            return self.ledger.record_retry(image_id, owner, error)
        except Exception:
            log.exception("lease_release_failed")
            return False

    def _finish(self, job: Job, owner: str, claim: Claimed, outcome: Any) -> Result:
        t_done = now_ms()
        if isinstance(outcome, Done):
            fields = dict(outcome.fields)
            metrics = dict(outcome.metrics)
            t_uploaded = claim.item.get("t_uploaded", fields.get("t_uploaded"))
            if t_uploaded is not None:
                fields["end_to_end_ms"] = t_done - num(t_uploaded)
                metrics["EndToEndMs"] = fields["end_to_end_ms"]
            scan_ms = _scan_latency_ms(job, claim, fields)
            if scan_ms is not None:
                metrics["ScanLatencyMs"] = scan_ms
            if self.ledger.complete(job.image_id, owner, fields, now=t_done):
                log.info(
                    "done",
                    processing_ms=fields.get("processing_ms"),
                    end_to_end_ms=fields.get("end_to_end_ms"),
                    bytes_out=fields.get("bytes_out"),
                    attempts=claim.attempts,
                )
                self.metrics.emit("Done", metrics)
            else:
                log.warning("lease_lost_on_complete")  # outputs are valid: deterministic keys
                self.metrics.emit("LeaseLost")
            return Result.TERMINAL
        if self.ledger.reject(job.image_id, owner, outcome.code, outcome.detail, outcome.fields, now=t_done):
            log.info("rejected", reason_code=outcome.code, reason_detail=outcome.detail, source=job.source)
            scan_ms = _scan_latency_ms(job, claim, outcome.fields)
            self.metrics.emit("Rejected", {"ScanLatencyMs": scan_ms} if scan_ms is not None else None)
        else:
            log.warning("lease_lost_on_reject", reason_code=outcome.code)
            self.metrics.emit("LeaseLost")
        return Result.TERMINAL
