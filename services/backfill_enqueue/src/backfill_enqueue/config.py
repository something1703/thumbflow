"""Settings from environment variables (set by Terraform on the function; nothing is hard-coded).

QUEUE_URL            backfill queue URL (required)
DEFAULT_SPEC_VERSION spec version used when the job carries no `spec_version` user argument (default 2)
"""

from __future__ import annotations

import os

from pydantic import BaseModel, ConfigDict, Field

SPEC_VERSION_MAX = 1000


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    queue_url: str = Field(min_length=10, pattern=r"^https://")
    default_spec_version: int = Field(default=2, ge=1, le=SPEC_VERSION_MAX)


def load_settings() -> Settings:
    values: dict[str, str] = {}
    if "QUEUE_URL" in os.environ:
        values["queue_url"] = os.environ["QUEUE_URL"]
    if "DEFAULT_SPEC_VERSION" in os.environ:
        values["default_spec_version"] = os.environ["DEFAULT_SPEC_VERSION"]
    return Settings.model_validate(values)
