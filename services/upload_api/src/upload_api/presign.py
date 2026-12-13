"""Presigned POST for the originals bucket (architecture §11).

Conditions are exactly: bucket, the exact key, `content-length-range 1..MAX_BYTES`, the exact `Content-Type`, the exact
`x-amz-meta-run-id`, expiry POST_EXPIRY_S (300 s). boto3 adds the signature fields and, because the Lambda role uses
temporary credentials, `x-amz-security-token`. The returned fields embed that session token: never log them.
Default SSE-KMS on the bucket encrypts the object; the role's kms:GenerateDataKey (via S3) makes that work.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client


def presigned_post(
    s3: S3Client, *, bucket: str, key: str, content_type: str, run_id: str, max_bytes: int, expiry_s: int
) -> dict[str, Any]:
    fields = {"Content-Type": content_type, "x-amz-meta-run-id": run_id}
    conditions: list[Any] = [
        {"Content-Type": content_type},
        {"x-amz-meta-run-id": run_id},
        ["content-length-range", 1, max_bytes],
    ]
    post = s3.generate_presigned_post(Bucket=bucket, Key=key, Fields=fields, Conditions=conditions, ExpiresIn=expiry_s)
    return {"url": post["url"], "fields": dict(post["fields"])}
