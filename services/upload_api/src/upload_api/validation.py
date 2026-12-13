"""Request validation for POST /v1/uploads (contracts §9). Pure functions: no AWS, no settings lookups."""

from __future__ import annotations

import json
from dataclasses import dataclass

from upload_api.config import EXTENSIONS
from upload_api.ids import RUN_ID_RE

MAX_FILENAME = 255
DEFAULT_RUN_ID = "adhoc"


class ValidationFailure(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class UploadRequest:
    content_type: str
    size_bytes: int
    run_id: str
    ext: str


def parse_upload_request(body: str | None, allowed_types: tuple[str, ...], max_bytes: int) -> UploadRequest:
    """Validate the JSON body. The filename is informational only and never reaches a key (contracts §2)."""
    if not body:
        raise ValidationFailure("INVALID_BODY", "request body must be a JSON object")
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValidationFailure("INVALID_BODY", "request body is not valid JSON") from exc
    if not isinstance(data, dict):
        raise ValidationFailure("INVALID_BODY", "request body must be a JSON object")

    content_type = data.get("content_type")
    if not isinstance(content_type, str) or content_type.strip().lower() not in allowed_types:
        raise ValidationFailure("UNSUPPORTED_TYPE", f"content_type must be one of {', '.join(allowed_types)}")
    content_type = content_type.strip().lower()

    size = data.get("size_bytes")
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        raise ValidationFailure("INVALID_SIZE", "size_bytes must be a positive integer")
    if size > max_bytes:
        raise ValidationFailure("TOO_LARGE", f"size_bytes must be at most {max_bytes}")

    run_id = data.get("run_id", DEFAULT_RUN_ID)
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        raise ValidationFailure("INVALID_RUN_ID", "run_id must match ^[a-z0-9-]{3,40}$")

    filename = data.get("filename")
    if filename is not None and (not isinstance(filename, str) or len(filename) > MAX_FILENAME):
        raise ValidationFailure("INVALID_FILENAME", f"filename must be a string of at most {MAX_FILENAME} characters")

    return UploadRequest(content_type=content_type, size_bytes=size, run_id=run_id, ext=EXTENSIONS[content_type])
