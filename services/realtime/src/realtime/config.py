"""Settings for the realtime Lambdas — the only place environment variables are read.

Terraform (`infra/modules/realtime`) sets them; they hold resource names and URLs only, never secrets.
Each handler builds only the settings class it needs, so a function missing an unrelated variable still starts.
"""

from __future__ import annotations

from functools import cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

CONNECTION_TTL_S = 7200  # API Gateway closes WebSocket connections after 2 h anyway


class ConnectionSettings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    connections_table: str
    connection_ttl_s: int = Field(default=CONNECTION_TTL_S, ge=60, le=86_400)


class FanoutSettings(ConnectionSettings):
    """Broadcast and events relay: post to connections through the management API."""

    ws_endpoint: str = Field(pattern=r"^https://")  # https://{api-id}.execute-api.{region}.amazonaws.com/{stage}
    live_service_name: str = ""
    backfill_service_name: str = ""
    send_threads: int = Field(default=16, ge=1, le=64)


class StatsSettings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    cluster_name: str
    live_service_name: str
    backfill_service_name: str
    live_queue_url: str
    live_dlq_url: str
    backfill_queue_url: str
    backfill_dlq_url: str
    scaling_mode: Literal["step_visible", "backlog_per_task"] = "step_visible"
    malware_gate: bool = False
    stats_cache_s: float = Field(default=1.0, ge=0, le=10)


@cache
def connection_settings() -> ConnectionSettings:
    return ConnectionSettings()  # type: ignore[call-arg]


@cache
def fanout_settings() -> FanoutSettings:
    return FanoutSettings()  # type: ignore[call-arg]


@cache
def stats_settings() -> StatsSettings:
    return StatsSettings()  # type: ignore[call-arg]
