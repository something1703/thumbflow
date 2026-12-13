from __future__ import annotations

from collections.abc import Iterator

import boto3
import pytest
from moto import mock_aws

import deploy_worker


@pytest.fixture
def ssm(monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    for k, v in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": "ap-south-1",
    }.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        yield boto3.client("ssm")


@pytest.mark.parametrize(
    ("value", "experiment", "refused"),
    [("off", False, False), ("on", False, True), ("on", True, False), ("On ", False, True)],
)
def test_chaos_guard(ssm: object, value: str, experiment: bool, refused: bool) -> None:
    ssm.put_parameter(Name="/uc15/dev/worker/CHAOS_HOOKS", Type="String", Value=value)  # type: ignore[attr-defined]
    message = deploy_worker.chaos_guard(ssm, "dev", experiment=experiment)
    assert (message is not None) is refused
    if refused:
        assert message is not None and "CHAOS_HOOKS is 'on'" in message


def test_next_revision_swaps_only_the_worker_image() -> None:
    described = {
        "family": "uc15-dev-worker-live",
        "containerDefinitions": [{"name": "worker", "image": "repo:sha-old", "cpu": 0}],
        "cpu": "512",
        "memory": "1024",
        "revision": 7,
        "status": "ACTIVE",
        "volumes": [],
    }
    spec = deploy_worker.next_revision(described, [{"key": "Project", "value": "uc15"}], "repo:sha-new")
    assert spec["containerDefinitions"][0]["image"] == "repo:sha-new"
    assert described["containerDefinitions"][0]["image"] == "repo:sha-old"  # input untouched
    assert "revision" not in spec and "status" not in spec and "volumes" not in spec
    assert spec["tags"] == [{"key": "Project", "value": "uc15"}]
