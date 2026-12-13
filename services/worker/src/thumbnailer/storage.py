"""S3 I/O: download the exact object version (streamed), upload outputs with contract headers."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from botocore.exceptions import ClientError

from thumbnailer.errors import Reject
from thumbnailer.spec import CACHE_CONTROL

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

MISSING = frozenset({"NoSuchKey", "NoSuchVersion", "404", "NotFound"})
CHUNK = 1024 * 1024


@dataclass(frozen=True)
class Download:
    path: Path
    size: int
    content_type: str | None
    version_id: str | None
    metadata: dict[str, str] = field(default_factory=dict)
    last_modified_ms: int | None = None  # S3 LastModified (whole seconds): when the upload finished


class Storage:
    def __init__(self, s3: S3Client, thumbnails_bucket: str, max_bytes: int) -> None:
        self._s3 = s3
        self._thumbnails = thumbnails_bucket
        self._max_bytes = max_bytes

    def download(self, bucket: str, key: str, version_id: str | None, dest: Path) -> Download:
        request: dict[str, Any] = {"Bucket": bucket, "Key": key}
        if version_id:
            request["VersionId"] = version_id  # never "latest": an overwrite must not change what we process
        try:
            response = self._s3.get_object(**request)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in MISSING:
                raise Reject("MISSING_OBJECT", f"{key} version {version_id} no longer exists") from exc
            raise
        body = response["Body"]
        size = int(response.get("ContentLength", 0))
        try:
            if size > self._max_bytes:
                raise Reject("TOO_LARGE", f"{size} bytes exceeds {self._max_bytes}")
            if size == 0:
                raise Reject("EMPTY", "object has no bytes")
            written = 0
            with dest.open("wb") as handle:
                for chunk in body.iter_chunks(CHUNK):
                    written += len(chunk)
                    if written > self._max_bytes:
                        raise Reject("TOO_LARGE", f"stream exceeded {self._max_bytes} bytes")
                    handle.write(chunk)
        finally:
            body.close()
        modified = response.get("LastModified")
        return Download(
            path=dest,
            size=written,
            content_type=response.get("ContentType"),
            version_id=response.get("VersionId"),
            metadata={k.lower(): v for k, v in response.get("Metadata", {}).items()},
            last_modified_ms=int(modified.timestamp() * 1000) if modified is not None else None,
        )

    def upload(self, key: str, data: bytes, content_type: str) -> None:
        self._s3.put_object(
            Bucket=self._thumbnails, Key=key, Body=data, ContentType=content_type, CacheControl=CACHE_CONTROL
        )
