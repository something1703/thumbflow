"""Failure taxonomy: Reject (bad input, terminal), Retryable (transient), everything else = unhandled."""

from __future__ import annotations

from typing import Literal

from botocore.exceptions import (
    ClientError,
    ConnectionClosedError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)

ReasonCode = Literal[
    "UNSUPPORTED_FORMAT", "TOO_LARGE", "TOO_MANY_PIXELS", "CORRUPT", "EMPTY", "MALWARE", "UNSCANNABLE", "MISSING_OBJECT"
]

RETRYABLE_CODES = frozenset(
    {
        "Throttling",
        "ThrottlingException",
        "ThrottledException",
        "RequestThrottledException",
        "SlowDown",
        "ProvisionedThroughputExceededException",
        "RequestLimitExceeded",
        "TransactionInProgressException",
        "InternalError",
        "InternalServerError",
        "ServiceUnavailable",
        "RequestTimeout",
        "RequestTimeoutException",
    }
)


class Reject(Exception):
    def __init__(self, code: ReasonCode, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code: ReasonCode = code
        self.detail = detail


class Retryable(Exception):
    """Transient failure: leave the message, back off its visibility."""


class ChaosCrash(RuntimeError):
    """x-amz-meta-chaos: crash with CHAOS_HOOKS=on (ADR-021): an unhandled error after the claim."""


class ChaosHang(RuntimeError):
    """x-amz-meta-chaos: hang with CHAOS_HOOKS=on: the process stops making progress (auto-healing demo)."""


def is_retryable(exc: BaseException) -> bool:
    if isinstance(
        exc, Retryable | EndpointConnectionError | ConnectTimeoutError | ReadTimeoutError | ConnectionClosedError
    ):
        return True
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {})
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
        return error.get("Code", "") in RETRYABLE_CODES or status >= 500
    return False
