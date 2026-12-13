from __future__ import annotations

import csv
import io
import json
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote_plus

import boto3
import pytest
from moto import mock_aws

import backfill_manifest as bm

ORIGINALS = "uc15-test-originals-123456789012"
RUNS = "uc15-test-runs-123456789012"
FUNCTION_ARN = "arn:aws:lambda:ap-south-1:123456789012:function:uc15-test-backfill-enqueue"
ROLE_ARN = "arn:aws:iam::123456789012:role/uc15-test-batch-operations"
OUTPUTS: dict[str, Any] = {
    "bucket_names": {"originals": ORIGINALS, "runs": RUNS},
    "backfill": {"function_arn": FUNCTION_ARN, "batch_role_arn": ROLE_ARN, "batch_prefix": "runs/batch"},
}


class FakeS3Control:
    """Records create_job and replays a scripted sequence of describe_job answers."""

    def __init__(self, statuses: list[dict[str, Any]] | None = None) -> None:
        self.created: list[dict[str, Any]] = []
        self.statuses = statuses or []
        self.described = 0

    def create_job(self, **kwargs: Any) -> dict[str, str]:
        self.created.append(kwargs)
        return {"JobId": "job-0001"}

    def describe_job(self, **kwargs: Any) -> dict[str, Any]:
        assert kwargs["JobId"] == "job-0001"
        job = self.statuses[min(self.described, len(self.statuses) - 1)]
        self.described += 1
        return {"Job": job}


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    for k, v in {
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_DEFAULT_REGION": "ap-south-1",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(bm, "stack_outputs", lambda env: OUTPUTS)
    with mock_aws():
        s3 = boto3.client("s3", region_name="ap-south-1")
        for name in (ORIGINALS, RUNS):
            s3.create_bucket(Bucket=name, CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        s3.put_bucket_versioning(Bucket=ORIGINALS, VersioningConfiguration={"Status": "Enabled"})
        yield s3


@pytest.fixture
def s3control(monkeypatch: pytest.MonkeyPatch) -> FakeS3Control:
    fake = FakeS3Control([{"Status": "Complete", "ProgressSummary": {"TotalNumberOfTasks": 2}}])
    real: Any = boto3.client

    def client(name: str, *args: Any, **kwargs: Any) -> Any:
        return fake if name == "s3control" else real(name, *args, **kwargs)

    monkeypatch.setattr(boto3, "client", client)
    return fake


def put(s3: Any, key: str, body: bytes = b"x") -> str:
    return str(s3.put_object(Bucket=ORIGINALS, Key=key, Body=body)["VersionId"])


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, Any]]:
    code = bm.main(["--env", "test", *argv])
    out = capsys.readouterr().out.strip()
    return code, json.loads(out) if out else {}


def runs_keys(s3: Any) -> list[str]:
    return [o["Key"] for o in s3.list_objects_v2(Bucket=RUNS).get("Contents", [])]


# ---------------------------------------------------------------------------------------------- listing


def test_latest_versions_only(aws: Any) -> None:
    put(aws, "uploads/a/original.jpg", b"v1")
    newest = put(aws, "uploads/a/original.jpg", b"v2")
    only = put(aws, "uploads/b/original.png")
    put(aws, "other/c.jpg")

    assert sorted(bm.latest_versions(aws, ORIGINALS)) == [
        ("uploads/a/original.jpg", newest),
        ("uploads/b/original.png", only),
    ]


def test_deleted_and_placeholder_keys_are_skipped(aws: Any) -> None:
    put(aws, "uploads/gone/original.jpg")
    aws.delete_object(
        Bucket=ORIGINALS, Key="uploads/gone/original.jpg"
    )  # delete marker becomes the latest entry
    put(aws, "uploads/folder/", b"")
    keep = put(aws, "uploads/keep/original.webp")

    assert list(bm.latest_versions(aws, ORIGINALS)) == [("uploads/keep/original.webp", keep)]


def test_listing_follows_pagination() -> None:
    pages = [
        {"Versions": [{"Key": "uploads/1.jpg", "VersionId": "v1", "IsLatest": True}], "DeleteMarkers": []},
        {"Versions": [{"Key": "uploads/1.jpg", "VersionId": "v0", "IsLatest": False}]},
        {"Versions": [{"Key": "uploads/2.jpg", "VersionId": "v2", "IsLatest": True}]},
        {},
    ]

    class Paginator:
        def paginate(self, **kwargs: Any) -> list[dict[str, Any]]:
            assert kwargs == {"Bucket": "b", "Prefix": "uploads/"}
            return pages

    class Client:
        def get_paginator(self, name: str) -> Paginator:
            assert name == "list_object_versions"
            return Paginator()

    assert list(bm.latest_versions(Client(), "b")) == [("uploads/1.jpg", "v1"), ("uploads/2.jpg", "v2")]  # type: ignore[arg-type]


# ---------------------------------------------------------------------------------------------- manifest


def test_manifest_is_headerless_and_keys_are_url_encoded() -> None:
    rows = [("uploads/a/original.jpg", "v1"), ("uploads/sp ace+plus/é.jpg", "v.2_x")]
    body = bm.manifest_csv("bkt", rows)

    parsed = list(csv.reader(io.StringIO(body)))
    assert parsed[0] == ["bkt", "uploads/a/original.jpg", "v1"]
    assert parsed[1][0] == "bkt" and parsed[1][2] == "v.2_x"
    assert "bucket,key" not in body.lower()  # no header row: Batch Operations would treat it as an object
    assert " " not in parsed[1][1] and "%20" in parsed[1][1] and "%2B" in parsed[1][1]
    assert [unquote_plus(r[1]) for r in parsed] == [k for k, _ in rows]  # what the Lambda decodes


def test_names_and_keys() -> None:
    assert (
        bm.default_job_name(2, datetime(2026, 12, 14, 10, 5, 9, tzinfo=UTC)) == "backfill-v2-20261214t100509z"
    )
    assert bm.JOB_NAME.match(bm.default_job_name(2))
    assert bm.manifest_key("runs/batch/", "job-1") == "runs/batch/manifests/job-1.csv"


def test_job_request_shape() -> None:
    request = bm.job_request(
        bm.JobSpec(
            account_id="123456789012",
            job_name="backfill-v2-x",
            function_arn=FUNCTION_ARN,
            role_arn=ROLE_ARN,
            spec_version=2,
            runs_bucket=RUNS,
            manifest_key="runs/batch/manifests/backfill-v2-x.csv",
            manifest_etag="abc123",
            batch_prefix="runs/batch",
            idempotency_key="tok",
        )
    )
    assert request["ConfirmationRequired"] is False
    assert request["Operation"]["LambdaInvoke"] == {
        "FunctionArn": FUNCTION_ARN,
        "InvocationSchemaVersion": "2.0",
        "UserArguments": {"spec_version": "2"},
    }
    assert request["Manifest"]["Spec"] == {
        "Format": "S3BatchOperations_CSV_20180820",
        "Fields": ["Bucket", "Key", "VersionId"],
    }
    assert request["Manifest"]["Location"] == {
        "ObjectArn": f"arn:aws:s3:::{RUNS}/runs/batch/manifests/backfill-v2-x.csv",
        "ETag": "abc123",
    }
    assert request["Report"] == {
        "Bucket": f"arn:aws:s3:::{RUNS}",
        "Format": "Report_CSV_20180820",
        "Enabled": True,
        "Prefix": "runs/batch/reports",
        "ReportScope": "AllTasks",
    }
    assert (
        request["RoleArn"] == ROLE_ARN
        and request["ClientRequestToken"] == "tok"
        and request["AccountId"] == "123456789012"
    )


def test_request_is_valid_for_the_boto3_model(aws: Any) -> None:
    """The real s3control model accepts exactly these argument names (no AWS call is made)."""
    client = boto3.client("s3control", region_name="ap-south-1")
    shape = client.meta.service_model.operation_model("CreateJob").input_shape
    request = bm.job_request(
        bm.JobSpec("1" * 12, "n", FUNCTION_ARN, ROLE_ARN, 2, RUNS, "k.csv", "e", "runs/batch", "t")
    )
    assert set(request) <= set(shape.members)
    assert set(request["Operation"]["LambdaInvoke"]) <= set(
        shape.members["Operation"].members["LambdaInvoke"].members
    )


# ---------------------------------------------------------------------------------------------- main


def test_dry_run_uploads_nothing(aws: Any, capsys: pytest.CaptureFixture[str]) -> None:
    put(aws, "uploads/a/original.jpg")
    code, out = run(capsys, "--spec", "2", "--dry-run")
    assert code == 0 and out["objects"] == 1 and out["dry_run"] is True and "manifest" not in out
    assert runs_keys(aws) == []


def test_manifest_is_uploaded_without_creating_a_job(
    aws: Any, capsys: pytest.CaptureFixture[str], s3control: FakeS3Control
) -> None:
    version = put(aws, "uploads/a/original.jpg")
    put(aws, "uploads/b/original.png")
    code, out = run(capsys, "--spec", "2", "--job", "backfill-demo")

    assert code == 0 and out["objects"] == 2 and "job_id" not in out
    assert out["manifest"] == f"s3://{RUNS}/runs/batch/manifests/backfill-demo.csv"
    assert runs_keys(aws) == ["runs/batch/manifests/backfill-demo.csv"]
    body = aws.get_object(Bucket=RUNS, Key="runs/batch/manifests/backfill-demo.csv")["Body"].read().decode()
    assert body.splitlines()[0] == f"{ORIGINALS},uploads/a/original.jpg,{version}"
    assert s3control.created == []


def test_limit_caps_the_manifest(aws: Any, capsys: pytest.CaptureFixture[str]) -> None:
    for i in range(5):
        put(aws, f"uploads/{i}/original.jpg")
    _, out = run(capsys, "--spec", "2", "--dry-run", "--limit", "3")
    assert out["objects"] == 3


def test_create_job_prints_the_job_id(
    aws: Any, capsys: pytest.CaptureFixture[str], s3control: FakeS3Control
) -> None:
    put(aws, "uploads/a/original.jpg")
    code, out = run(capsys, "--spec", "2", "--job", "backfill-demo", "--create-job")

    assert code == 0 and out["job_id"] == "job-0001"
    assert out["report_prefix"] == f"s3://{RUNS}/runs/batch/reports/job-job-0001/"
    [request] = s3control.created
    assert request["AccountId"] == "123456789012"  # moto's STS account
    assert request["Manifest"]["Location"]["ETag"] == out["manifest_etag"]
    assert request["Operation"]["LambdaInvoke"]["UserArguments"] == {"spec_version": "2"}
    assert s3control.described == 0  # no --wait


def test_create_job_waits_for_completion(
    aws: Any, capsys: pytest.CaptureFixture[str], s3control: FakeS3Control, monkeypatch: pytest.MonkeyPatch
) -> None:
    put(aws, "uploads/a/original.jpg")
    monkeypatch.setattr(time, "sleep", lambda _: None)
    s3control.statuses = [
        {"Status": "Active", "ProgressSummary": {"TotalNumberOfTasks": 1, "NumberOfTasksSucceeded": 0}},
        {
            "Status": "Complete",
            "ProgressSummary": {
                "TotalNumberOfTasks": 1,
                "NumberOfTasksSucceeded": 1,
                "NumberOfTasksFailed": 0,
            },
        },
    ]
    code, out = run(capsys, "--spec", "2", "--create-job", "--wait", "60")

    assert code == 0 and s3control.described == 2
    assert (out["status"], out["tasks_total"], out["tasks_succeeded"], out["tasks_failed"]) == (
        "Complete",
        1,
        1,
        0,
    )


@pytest.mark.parametrize(
    "final",
    [
        {
            "Status": "Complete",
            "ProgressSummary": {
                "TotalNumberOfTasks": 2,
                "NumberOfTasksSucceeded": 1,
                "NumberOfTasksFailed": 1,
            },
        },
        {"Status": "Failed", "ProgressSummary": {"TotalNumberOfTasks": 2}},
    ],
)
def test_failed_tasks_or_job_exit_nonzero(
    aws: Any, capsys: pytest.CaptureFixture[str], s3control: FakeS3Control, final: dict[str, Any]
) -> None:
    put(aws, "uploads/a/original.jpg")
    s3control.statuses = [final]
    code, out = run(capsys, "--spec", "2", "--create-job", "--wait", "5")
    assert code == 1 and out["status"] == final["Status"]


def test_empty_listing_is_an_error(aws: Any, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run(capsys, "--spec", "2")
    assert code == 2 and out["objects"] == 0
    assert runs_keys(aws) == []


def test_create_job_needs_function_and_role(
    aws: Any, capsys: pytest.CaptureFixture[str], s3control: FakeS3Control, monkeypatch: pytest.MonkeyPatch
) -> None:
    put(aws, "uploads/a/original.jpg")
    monkeypatch.setattr(bm, "stack_outputs", lambda env: {"bucket_names": OUTPUTS["bucket_names"]})
    code, _ = run(capsys, "--spec", "2", "--create-job")
    assert code == 2 and s3control.created == []

    code, out = run(
        capsys, "--spec", "2", "--create-job", "--function-arn", FUNCTION_ARN, "--role-arn", ROLE_ARN
    )
    assert code == 0 and out["job_id"] == "job-0001"
    assert (
        s3control.created[0]["Report"]["Prefix"] == "runs/batch/reports"
    )  # default prefix without the stack output


def test_wait_for_job_returns_at_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeS3Control([{"Status": "Active"}])
    fake.create_job()
    clock = iter([0.0, 1.0, 2.0, 100.0])
    monkeypatch.setattr(time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(time, "sleep", lambda _: None)
    job = bm.wait_for_job(fake, "123456789012", "job-0001", timeout_s=10)
    assert job["Status"] == "Active" and fake.described == 3


@pytest.mark.parametrize(
    "argv",
    [
        ["--spec", "0"],
        ["--spec", "1001"],
        ["--spec", "2", "--job", "Bad_Name"],
        ["--spec", "2", "--job", "ab"],
        ["--spec", "2", "--limit", "-1"],
        ["--spec", "2", "--dry-run", "--create-job"],
        ["--spec", "2", "--prefix", "thumbnails/"],
        [],
    ],
)
def test_bad_arguments_are_refused(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        bm.parse_args(argv)
