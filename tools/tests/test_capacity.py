from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import boto3
import pytest
from moto import mock_aws
from proof_helpers import ENV_VARS, REGION, build_stack

import capacity


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for k, v in ENV_VARS.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        yield


def register(aas: object, resource: str, low: int, high: int) -> None:
    capacity.set_bounds(aas, resource, low, high)


def test_pause_zeroes_bounds_and_desired_count_and_resume_restores_them(aws: None, tmp_path: Path) -> None:
    targets = build_stack(with_services=True)
    aas, ecs = (
        boto3.client("application-autoscaling", region_name=REGION),
        boto3.client("ecs", region_name=REGION),
    )
    for lane, high in (("live", 10), ("backfill", 2)):
        register(aas, targets.resource_id(lane), 0, high)
    ecs.update_service(cluster="uc15-dev", service="uc15-dev-worker-live", desiredCount=7)
    path = tmp_path / "pause.json"

    saved = capacity.pause(aas, ecs, targets, path)

    assert saved == {"live": {"min": 0, "max": 10}, "backfill": {"min": 0, "max": 2}}
    for lane in ("live", "backfill"):
        assert capacity.current_bounds(aas, targets.resource_id(lane)) == (0, 0)
    described = ecs.describe_services(cluster="uc15-dev", services=["uc15-dev-worker-live"])["services"][0]
    assert described["desiredCount"] == 0
    assert json.loads(path.read_text()) == saved

    restored = capacity.resume(aas, targets, path)

    assert restored == {"live": (0, 10), "backfill": (0, 2)}
    assert capacity.current_bounds(aas, targets.resource_id("live")) == (0, 10)
    assert not path.exists()


def test_a_second_pause_keeps_the_original_bounds(aws: None, tmp_path: Path) -> None:
    targets = build_stack(with_services=True)
    aas, ecs = (
        boto3.client("application-autoscaling", region_name=REGION),
        boto3.client("ecs", region_name=REGION),
    )
    register(aas, targets.resource_id("live"), 1, 10)
    register(aas, targets.resource_id("backfill"), 0, 2)
    path = tmp_path / "pause.json"

    capacity.pause(aas, ecs, targets, path)
    again = capacity.pause(aas, ecs, targets, path)

    assert again["live"] == {"min": 1, "max": 10}
    assert capacity.resume(aas, targets, path)["live"] == (1, 10)


def test_resume_without_a_pause_file_uses_terraform_max_and_zero_min(aws: None, tmp_path: Path) -> None:
    targets = build_stack(with_services=True)
    aas = boto3.client("application-autoscaling", region_name=REGION)

    assert capacity.resume(aas, targets, tmp_path / "none.json") == {"live": (0, 10), "backfill": (0, 2)}
