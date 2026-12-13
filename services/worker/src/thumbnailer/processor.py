"""One Job -> Done or Rejected. Knows S3, the engine and the spec; knows nothing about SQS."""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from thumbnailer import chaos
from thumbnailer import logging as jlog
from thumbnailer.engine.base import Engine
from thumbnailer.errors import Reject
from thumbnailer.ids import thumbnail_key, valid_run_id
from thumbnailer.ledger import now_ms
from thumbnailer.messages import Job
from thumbnailer.sniff import sniff
from thumbnailer.spec import variants
from thumbnailer.storage import Storage

log = jlog.get(__name__)


@dataclass(frozen=True)
class Done:
    fields: dict[str, Any]
    metrics: dict[str, float]


@dataclass(frozen=True)
class Rejected:
    code: str
    detail: str
    fields: dict[str, Any] = field(default_factory=dict)


class Processor:
    def __init__(
        self,
        storage: Storage,
        engine: Engine,
        max_bytes: int,
        work_dir: str,
        chaos_hooks: bool,
        task_fields: dict[str, str],
    ) -> None:
        self._storage = storage
        self._engine = engine
        self._max_bytes = max_bytes
        self._work_dir = Path(work_dir)
        self._chaos = chaos_hooks
        self._task_fields = task_fields

    def run(self, job: Job, attempts: int, received_ms: int) -> Done | Rejected:
        if not job.scan_clean:
            # Never GetObject for anything GuardDuty did not clear: the bucket policy would deny it anyway.
            code = "MALWARE" if job.scan_result == "THREATS_FOUND" else "UNSCANNABLE"
            return Rejected(code, f"scan {job.scan_status}/{job.scan_result}")
        if job.size is not None and job.size > self._max_bytes:
            return Rejected("TOO_LARGE", f"{job.size} bytes exceeds {self._max_bytes}")
        self._work_dir.mkdir(parents=True, exist_ok=True)
        scratch = Path(tempfile.mkdtemp(prefix=f"{job.image_id}-", dir=self._work_dir))
        started = now_ms()
        try:
            try:
                download = self._storage.download(job.bucket, job.key, job.version_id, scratch / "original")
            except Reject as exc:
                return Rejected(exc.code, exc.detail)
            run_id = valid_run_id(download.metadata.get("run-id"))
            base: dict[str, Any] = {
                "src_bytes": download.size,
                "src_content_type": download.content_type,
                "run_id": run_id,
                "engine": self._engine.name,
                **self._task_fields,
            }
            if job.source == "guardduty" and download.last_modified_ms is not None:
                # Gate on: no S3 event carries the upload time, so take it from the object (clean scans only).
                base["t_uploaded"] = download.last_modified_ms
            chaos.check(self._chaos, download.metadata, attempts)
            fmt = sniff(download.path)
            if fmt is None:
                return Rejected("UNSUPPORTED_FORMAT", "magic bytes are not JPEG, PNG or WebP", base)
            try:
                probe = self._engine.probe(download.path, fmt)
                base.update(
                    width=probe.width,
                    height=probe.height,
                    megapixels=probe.megapixels,
                    format=probe.format,
                    had_gps=probe.had_gps,
                    orientation=probe.orientation,
                )
                outputs = self._engine.render(download.path, probe, variants(job.spec_version))
            except Reject as exc:
                return Rejected(exc.code, exc.detail, base)
            written: dict[str, dict[str, Any]] = {}
            for out in outputs:
                key = thumbnail_key(job.image_id, job.spec_version, out.variant, out.ext)
                self._storage.upload(key, out.data, out.content_type)
                written[out.name] = {"key": key, "bytes": len(out.data), "w": out.width, "h": out.height}
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        t_written = now_ms()
        bytes_out = sum(o["bytes"] for o in written.values())
        fields = {
            **base,
            "outputs": written,
            "spec_version": job.spec_version,
            "bytes_out": bytes_out,
            "t_written": t_written,
            "processing_ms": t_written - started,
        }
        metrics: dict[str, float] = {
            "ProcessingMs": t_written - started,
            "BytesIn": download.size,
            "BytesOut": bytes_out,
            "CompressionRatio": round(download.size / bytes_out, 3) if bytes_out else 0,
        }
        if job.sent_ts_ms is not None:
            fields["queue_wait_ms"] = max(0, received_ms - job.sent_ts_ms)
            metrics["QueueWaitMs"] = fields["queue_wait_ms"]
        return Done(fields=fields, metrics=metrics)
