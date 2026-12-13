"""Worker settings (02-contracts §7). The only place environment variables are read.

In ECS every value except LANE and AWS_REGION is injected from SSM Parameter Store through the task
definition `secrets` block, so changing a parameter and replacing tasks changes behaviour without a
new image (ADR-025).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

STOP_TIMEOUT_S = 110  # task definition stopTimeout (architecture §9); the drain must finish before it


class Settings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    queue_url: str
    lane: Literal["live", "backfill"] = "live"
    originals_bucket: str
    thumbnails_bucket: str
    table_name: str
    aws_region: str = "ap-south-1"

    spec_version: int = Field(default=1, ge=1, le=2)
    image_engine: Literal["vips", "pillow"] = "vips"
    worker_concurrency: int = Field(default=2, ge=1, le=16)
    vips_concurrency: int = Field(default=1, ge=1, le=8)
    vips_block_untrusted: bool = True
    max_bytes: int = Field(default=15_728_640, gt=0)
    max_pixels: int = Field(default=50_000_000, gt=0)
    visibility_timeout_s: int = Field(default=120, ge=30, le=43_200)
    heartbeat_s: int = Field(default=30, ge=5)
    receive_batch: int = Field(default=10, ge=1, le=10)
    receive_wait_s: int = Field(default=20, ge=0, le=20)
    shutdown_grace_s: int = Field(default=100, ge=1)
    protection_minutes: int = Field(default=10, ge=1, le=2880)
    chaos_hooks: bool = False
    # Baked into rehearsal images only (Dockerfile ARG FAULT_MODE, Phase 3.8): every job fails with a retryable error,
    # so the error-rate alarm trips and ECS rolls the deployment back. Never set through Parameter Store.
    fault_mode: Literal["none", "fail_all"] = "none"
    metrics_namespace: str = "UC15/Pipeline"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Provided by the ECS platform, absent elsewhere (then protection/task info are no-ops).
    ecs_container_metadata_uri_v4: str | None = None
    ecs_agent_uri: str | None = None
    heartbeat_file: str = "/tmp/heartbeat"  # noqa: S108 - /tmp is the task's only writable volume
    work_dir: str = "/tmp/work"  # noqa: S108

    @field_validator("chaos_hooks", mode="before")
    @classmethod
    def _on_off(cls, value: object) -> object:
        if isinstance(value, str) and value.strip().lower() in {"on", "off"}:
            return value.strip().lower() == "on"
        return value

    @model_validator(mode="after")
    def _consistent(self) -> Settings:
        if self.shutdown_grace_s >= STOP_TIMEOUT_S:
            raise ValueError(f"SHUTDOWN_GRACE_S must be < task stopTimeout ({STOP_TIMEOUT_S})")
        if self.heartbeat_s * 2 > self.visibility_timeout_s:
            raise ValueError("HEARTBEAT_S must be at most half of VISIBILITY_TIMEOUT_S")
        return self

    def public_view(self) -> dict[str, object]:
        """Settings safe to log at startup (no secrets exist, but keep URLs/limits only)."""
        return self.model_dump(exclude={"ecs_container_metadata_uri_v4", "ecs_agent_uri"})
