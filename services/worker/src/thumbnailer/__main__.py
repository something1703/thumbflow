"""Entry point: `python -m thumbnailer`."""

from __future__ import annotations

import os
import signal
import sys

import boto3
import pyvips
from botocore.config import Config

from thumbnailer import logging as jlog
from thumbnailer.config import Settings
from thumbnailer.engine import vips
from thumbnailer.engine.base import Engine
from thumbnailer.engine.pillow import PillowEngine
from thumbnailer.ledger import Ledger
from thumbnailer.metrics import Metrics
from thumbnailer.processor import Processor
from thumbnailer.protection import TaskProtection
from thumbnailer.runner import Runner
from thumbnailer.storage import Storage
from thumbnailer.taskinfo import discover

log = jlog.get("thumbnailer")


def build_engine(settings: Settings) -> Engine:
    if settings.image_engine == "pillow":
        return PillowEngine(settings.max_pixels)
    vips.configure(settings.vips_block_untrusted, settings.vips_concurrency)
    log.info(
        "libvips_ready",
        version=".".join(str(pyvips.version(i)) for i in range(3)),
        block_untrusted=settings.vips_block_untrusted,
    )
    return vips.VipsEngine(settings.max_pixels)


def main() -> int:
    # values come from the environment (Parameter Store via the task definition in ECS)
    settings = Settings()  # type: ignore[call-arg]
    jlog.configure(settings.log_level)
    boto_config = Config(
        region_name=settings.aws_region,
        retries={"mode": "standard", "max_attempts": 5},
        max_pool_connections=max(10, settings.worker_concurrency * 4),
    )
    session = boto3.session.Session()
    sqs = session.client("sqs", config=boto_config)
    s3 = session.client("s3", config=boto_config)
    ecs = session.client("ecs", config=boto_config) if settings.ecs_container_metadata_uri_v4 else None
    table = session.resource("dynamodb", config=boto_config).Table(settings.table_name)

    task = discover(settings.ecs_container_metadata_uri_v4, ecs)
    with jlog.bind(lane=settings.lane):
        log.info(
            "worker_started",
            settings=settings.public_view(),
            task_id=task.task_id,
            az=task.az,
            capacity=task.capacity,
            arch=task.arch,
            image_digest=task.image_digest,
        )
        engine = build_engine(settings)
        lease_ms = (settings.visibility_timeout_s - settings.heartbeat_s) * 1000
        ledger = Ledger(table, lease_ms)
        processor = Processor(
            Storage(s3, settings.thumbnails_bucket, settings.max_bytes),
            engine,
            settings.max_bytes,
            settings.work_dir,
            settings.chaos_hooks,
            task.as_fields(),
        )
        runner = Runner(
            settings,
            sqs,
            ledger,
            processor,
            Metrics(settings.metrics_namespace, settings.lane),
            TaskProtection(settings.ecs_agent_uri, settings.protection_minutes),
            task.task_id,
        )
        signal.signal(signal.SIGTERM, runner.request_stop)
        signal.signal(signal.SIGINT, runner.request_stop)
        if settings.chaos_hooks:
            log.warning("chaos_hooks_enabled")
        if settings.fault_mode != "none":
            log.warning("fault_mode_enabled", fault_mode=settings.fault_mode)
        code = runner.run()
        exit_now(code, runner.abandoned)
    return code


def exit_now(code: int, abandoned: int) -> None:
    """With jobs abandoned by the drain, exit without joining their threads (interpreter exit would wait for them
    until ECS sends SIGKILL). Their messages come back after the visibility timeout; their ledger leases expire."""
    if abandoned:
        log.warning("exit_with_abandoned_jobs", abandoned=abandoned)
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)


if __name__ == "__main__":
    sys.exit(main())
