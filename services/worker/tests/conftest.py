from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import Iterator
from typing import Any

import boto3
import pytest
from moto import mock_aws

os.environ.setdefault("AWS_DEFAULT_REGION", "ap-south-1")
for _k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_SECURITY_TOKEN"):
    os.environ[_k] = "testing"  # moto only; never real credentials
os.environ.pop("AWS_PROFILE", None)

TABLE = "uc15-test-images"


def create_table(ddb: Any, name: str = TABLE) -> Any:
    """Same shape as infra/modules/metadata (PK image_id, GSI by_run)."""
    return ddb.create_table(
        TableName=name,
        BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "image_id", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("image_id", "run_id", "created_at")],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "by_run",
                "Projection": {"ProjectionType": "ALL"},
                "KeySchema": [
                    {"AttributeName": "run_id", "KeyType": "HASH"},
                    {"AttributeName": "created_at", "KeyType": "RANGE"},
                ],
            }
        ],
    )


@pytest.fixture
def aws() -> Iterator[None]:
    with mock_aws():
        yield


@pytest.fixture
def table(aws: None) -> Any:
    return create_table(boto3.resource("dynamodb", region_name="ap-south-1"))


DDB_LOCAL_IMAGE = "amazon/dynamodb-local:2.5.4"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="session")
def ddb_local() -> Iterator[str]:
    """Real DynamoDB conditional-write semantics (moto is not atomic across threads)."""
    docker = shutil.which("docker")
    if docker is None or subprocess.run([docker, "info"], capture_output=True, check=False).returncode != 0:
        pytest.skip("docker not available for DynamoDB Local")
    port = _free_port()
    name = f"uc15-ddb-local-{uuid.uuid4().hex[:8]}"
    subprocess.run(
        [
            docker,
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "-p",
            f"127.0.0.1:{port}:8000",
            DDB_LOCAL_IMAGE,
            "-jar",
            "DynamoDBLocal.jar",
            "-inMemory",
        ],
        check=True,
        capture_output=True,
    )
    endpoint = f"http://127.0.0.1:{port}"
    try:
        client = boto3.client("dynamodb", endpoint_url=endpoint, region_name="ap-south-1")
        for _ in range(60):
            try:
                client.list_tables()
                break
            except Exception:
                time.sleep(0.5)
        yield endpoint
    finally:
        subprocess.run([docker, "rm", "-f", name], capture_output=True, check=False)


@pytest.fixture
def real_table(ddb_local: str) -> Any:
    ddb = boto3.resource("dynamodb", endpoint_url=ddb_local, region_name="ap-south-1")
    table = create_table(ddb, f"uc15-race-{uuid.uuid4().hex[:8]}")  # fresh table per test
    table.wait_until_exists()
    return table
