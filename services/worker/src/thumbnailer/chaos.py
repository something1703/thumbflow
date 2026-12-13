"""CHAOS_HOOKS test instrumentation (ADR-021, 02-contracts §7). Off by default; never on outside experiments."""

from __future__ import annotations

from thumbnailer.errors import ChaosCrash, ChaosHang


def check(enabled: bool, metadata: dict[str, str], attempts: int) -> None:
    """Called after the claim and download. crash -> unhandled error (DLQ path); hang -> stop making progress.

    `hang` fires only on the first attempt so the redelivered message completes on the replacement task.
    """
    if not enabled:
        return
    mode = metadata.get("chaos")
    if mode == "crash":
        raise ChaosCrash("chaos hook: crash after claim")
    if mode == "hang" and attempts == 1:
        raise ChaosHang("chaos hook: hang")
