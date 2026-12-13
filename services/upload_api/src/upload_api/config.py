"""Upload API settings (contracts §13). The only place configuration is read.

In Lambda the values live in Parameter Store under `PARAM_PREFIX` (e.g. `/uc15/dev/api`) and are fetched with the
Powertools parameters utility (GetParametersByPath, cached 60 s), so a parameter change reaches warm functions within
a minute without a redeploy. A plain environment variable of the same name overrides the parameter (local runs, tests).
"""

from __future__ import annotations

import os
from typing import Literal

from aws_lambda_powertools.utilities import parameters
from pydantic import BaseModel, ConfigDict, Field, field_validator

from upload_api import _build

PARAM_CACHE_S = 60
EXTENSIONS: dict[str, str] = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
FIELDS = ("ORIGINALS_BUCKET", "TABLE_NAME", "MAX_BYTES", "ALLOWED_TYPES", "CDN_BASE", "POST_EXPIRY_S")

FaultMode = Literal["none", "api_5xx"]


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    originals_bucket: str = Field(min_length=3)
    table_name: str = Field(min_length=3)
    max_bytes: int = Field(default=15_728_640, gt=0, le=5 * 1024**3)
    allowed_types: tuple[str, ...] = ("image/jpeg", "image/png", "image/webp")
    cdn_base: str = ""
    post_expiry_s: int = Field(default=300, ge=30, le=900)
    region: str = "ap-south-1"

    @field_validator("allowed_types", mode="before")
    @classmethod
    def _split(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(t.strip().lower() for t in value.split(",") if t.strip())
        return value

    @field_validator("allowed_types")
    @classmethod
    def _known(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = [t for t in value if t not in EXTENSIONS]
        if unknown or not value:
            raise ValueError(f"ALLOWED_TYPES must be a non-empty subset of {sorted(EXTENSIONS)}; got {list(value)}")
        return value

    @field_validator("cdn_base")
    @classmethod
    def _base(cls, value: str) -> str:
        # "/" (Parameter Store cannot hold an empty string) means "same origin": URLs become /t/...
        return value.strip().rstrip("/")


def load_settings() -> Settings:
    """Parameter Store values (60 s cache) overlaid with any same-named environment variables."""
    raw: dict[str, object] = {}
    prefix = os.environ.get("PARAM_PREFIX", "").rstrip("/")
    if prefix:
        fetched = parameters.get_parameters(prefix, max_age=PARAM_CACHE_S)
        raw.update({str(k).upper(): v for k, v in fetched.items()})
    raw.update({name: os.environ[name] for name in FIELDS if name in os.environ})
    raw["REGION"] = os.environ.get("AWS_REGION", "ap-south-1")
    return Settings.model_validate({k.lower(): v for k, v in raw.items()})


def fault_mode() -> FaultMode:
    """Baked at build time; the FAULT_MODE env var exists only so tests can exercise the path."""
    value = os.environ.get("FAULT_MODE", _build.FAULT_MODE).strip().lower()
    return "api_5xx" if value == "api_5xx" else "none"
