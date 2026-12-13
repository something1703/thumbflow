"""Shared Powertools logger, tracer and metrics (namespace and metric names from 02-contracts §8)."""

from __future__ import annotations

from aws_lambda_powertools import Logger, Metrics, Tracer
from aws_lambda_powertools.metrics import MetricUnit

SERVICE = "realtime"
NAMESPACE = "UC15/Pipeline"
WS_MESSAGES_SENT = "WsMessagesSent"

logger = Logger(service=SERVICE)
tracer = Tracer(service=SERVICE)
metrics = Metrics(namespace=NAMESPACE, service=SERVICE)


def count_sent(n: int) -> None:
    """Always emitted (0 included): a continuous series, and Powertools stays quiet about empty metric sets."""
    metrics.add_metric(name=WS_MESSAGES_SENT, unit=MetricUnit.Count, value=n)
