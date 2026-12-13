from __future__ import annotations

import json
from collections.abc import Iterator

import boto3
import pytest
from moto import mock_aws

import smoke
import uc15


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for k, v in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": "ap-south-1",
    }.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        yield


def test_outputs_from_parameter_store_in_ci(aws: None, monkeypatch: pytest.MonkeyPatch) -> None:
    view = {
        "table_name": "uc15-dev-images",
        "worker_services": {"live": {"service_name": "uc15-dev-worker-live"}},
    }
    boto3.client("ssm").put_parameter(Name="/uc15/dev/ci/outputs", Type="String", Value=json.dumps(view))
    monkeypatch.setenv("UC15_OUTPUTS_SOURCE", "ssm")

    assert uc15.stack_outputs("dev") == view


def test_outputs_from_parameter_store_names_the_env(aws: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UC15_OUTPUTS_SOURCE", "ssm")

    with pytest.raises(boto3.client("ssm").exceptions.ParameterNotFound):
        uc15.stack_outputs("staging")


def test_smoke_item_failures_names_every_problem() -> None:
    good = {f: 1 for f in smoke.REQUIRED_FIELDS} | {
        "status": "DONE",
        "outputs": {name: {} for name in smoke.EXPECTED},
        "worker_arch": "arm64",
        "had_gps": True,
        "src_version_id": "v1",
    }
    assert smoke.item_failures(good, "v1") == []
    bad = dict(good, status="REJECTED", worker_arch="x86_64", src_version_id="v0")
    del bad["t_done"]
    problems = smoke.item_failures(bad, "v1")
    assert any(p.startswith("status REJECTED") for p in problems)
    assert "missing t_done" in problems and "worker_arch x86_64" in problems
    assert "processed a different object version" in problems
