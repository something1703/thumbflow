"""Lambda entry point `upload_api.app.handler` (architecture §11, contracts §9).

Routes (HTTP API payload 2.0; the `/api` prefix added by CloudFront is stripped):
  POST /v1/uploads        -> 201 {image_id, upload{url, fields}, expires_at, status_url, ws_topic}
  GET  /v1/images/{id}    -> 200 ledger item minus lease fields, plus urls; 404 if unknown
Every response carries `Cache-Control: no-store` (only /v1/stats is cacheable, architecture §12).
"""

from __future__ import annotations

import json
import time
import warnings
from functools import cache
from typing import TYPE_CHECKING, Any

import boto3
from aws_lambda_powertools import Logger, Metrics, Tracer
from aws_lambda_powertools.event_handler import APIGatewayHttpResolver, Response, content_types
from aws_lambda_powertools.logging import correlation_paths
from aws_lambda_powertools.metrics import MetricUnit
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from upload_api.config import fault_mode, load_settings
from upload_api.ids import originals_key, parse_image_id, uuid7
from upload_api.ledger import AlreadyExists, get_public, iso, put_awaiting
from upload_api.presign import presigned_post
from upload_api.validation import ValidationFailure, parse_upload_request

if TYPE_CHECKING:
    from aws_lambda_powertools.utilities.typing import LambdaContext
    from mypy_boto3_dynamodb.service_resource import Table
    from mypy_boto3_s3 import S3Client

ID_ATTEMPTS = 3
NO_STORE = {"Cache-Control": "no-store"}

# GET /v1/images/{id} emits no metric by design; Powertools would warn on every such invocation.
warnings.filterwarnings("ignore", message="No application metrics to publish")

logger = Logger(service="upload-api")
tracer = Tracer()
metrics = Metrics(namespace="UC15/Pipeline", service="upload-api")
app = APIGatewayHttpResolver(strip_prefixes=["/api"])


class LedgerUnavailable(Exception):
    pass


@cache
def _table(region: str, name: str) -> Table:
    return boto3.resource("dynamodb", region_name=region).Table(name)


@cache
def _s3(region: str) -> S3Client:
    # Regional virtual-hosted endpoint: the browser POSTs to https://<bucket>.s3.<region>.amazonaws.com/ (no 307).
    return boto3.client(
        "s3",
        region_name=region,
        endpoint_url=f"https://s3.{region}.amazonaws.com",
        config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
    )


def _json(status: int, body: dict[str, Any]) -> Response[str]:
    return Response(
        status_code=status,
        content_type=content_types.APPLICATION_JSON,
        body=json.dumps(body, separators=(",", ":")),
        headers=dict(NO_STORE),
    )


def _error(status: int, code: str, message: str) -> Response[str]:
    return _json(status, {"error": {"code": code, "message": message}})


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


@app.post("/v1/uploads")
@tracer.capture_method
def create_upload() -> Response[str]:
    settings = load_settings()
    request = parse_upload_request(app.current_event.decoded_body, settings.allowed_types, settings.max_bytes)
    now = _now_ms()
    table = _table(settings.region, settings.table_name)

    image_id = key = ""
    for _ in range(ID_ATTEMPTS):
        image_id = uuid7(now)
        key = originals_key(image_id, request.ext)
        try:
            put_awaiting(
                table,
                image_id=image_id,
                run_id=request.run_id,
                bucket=settings.originals_bucket,
                key=key,
                content_type=request.content_type,
                size_bytes=request.size_bytes,
                now_ms=now,
            )
            break
        except AlreadyExists:
            logger.warning("image_id_collision", extra={"image_id": image_id})
        except (ClientError, BotoCoreError) as exc:
            raise LedgerUnavailable(type(exc).__name__) from exc
    else:
        raise LedgerUnavailable("no unique image_id after retries")

    upload = presigned_post(
        _s3(settings.region),
        bucket=settings.originals_bucket,
        key=key,
        content_type=request.content_type,
        run_id=request.run_id,
        max_bytes=settings.max_bytes,
        expiry_s=settings.post_expiry_s,
    )
    metrics.add_metric(name="UploadsAccepted", unit=MetricUnit.Count, value=1)
    # Never log `upload`: its fields carry the role's session token and the signature.
    logger.info(
        "upload_accepted",
        extra={
            "image_id": image_id,
            "run_id": request.run_id,
            "lane": "live",
            "content_type": request.content_type,
            "size_bytes": request.size_bytes,
        },
    )
    return _json(
        201,
        {
            "image_id": image_id,
            "upload": upload,
            "expires_at": iso(now + settings.post_expiry_s * 1000),
            "status_url": f"/api/v1/images/{image_id}",
            "ws_topic": f"image:{image_id}",
        },
    )


@app.get("/v1/images/<image_id>")
@tracer.capture_method
def get_image(image_id: str) -> Response[str]:
    canonical = parse_image_id(image_id)
    if canonical is None:
        return _error(400, "INVALID_IMAGE_ID", "image id must be a lowercase UUID")
    settings = load_settings()
    try:
        item = get_public(_table(settings.region, settings.table_name), canonical, settings.cdn_base)
    except (ClientError, BotoCoreError) as exc:
        raise LedgerUnavailable(type(exc).__name__) from exc
    if item is None:
        return _error(404, "NOT_FOUND", "unknown image id")
    return _json(200, item)


def _invalid(exc: ValidationFailure) -> Response[str]:
    metrics.add_metric(name="UploadsRejected", unit=MetricUnit.Count, value=1)
    logger.info("upload_rejected", extra={"code": exc.code})
    return _error(400, exc.code, exc.message)


def _ledger_down(exc: LedgerUnavailable) -> Response[str]:
    logger.exception("ledger_unavailable", extra={"cause": str(exc)})
    return _error(503, "LEDGER_UNAVAILABLE", "the image ledger is temporarily unavailable, retry shortly")


def _not_found(_: Exception) -> Response[str]:
    return _error(404, "NOT_FOUND", "no such route")


# Registered by call, not decorator: the Powertools decorators are untyped and would fail `mypy --strict`.
app.exception_handler(ValidationFailure)(_invalid)
app.exception_handler(LedgerUnavailable)(_ledger_down)
app.not_found(_not_found)


@logger.inject_lambda_context(correlation_id_path=correlation_paths.API_GATEWAY_HTTP)
@tracer.capture_lambda_handler
@metrics.log_metrics
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    if fault_mode() == "api_5xx":
        # Canary rollback rehearsal (Phase 4.9 / E7b): a handled 500 for every request trips api-5xx-rate.
        logger.warning("fault_injected", extra={"fault_mode": "api_5xx"})
        return {
            "statusCode": 500,
            "headers": {"Content-Type": "application/json", **NO_STORE},
            "body": json.dumps(
                {"error": {"code": "FAULT_INJECTED", "message": "rehearsal build (FAULT_MODE=api_5xx)"}}
            ),
        }
    return app.resolve(event, context)
