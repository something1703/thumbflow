"""Backfill manifest + S3 Batch Operations job (Phase 4.4, ADR-020, architecture §13).

1. ListObjectVersions under `uploads/` of the originals bucket, keep the latest version of every live key,
2. write them as a headerless CSV `bucket,key,versionId` (keys URL-encoded, as Batch Operations requires),
3. upload it to `<batch_prefix>/manifests/<job>.csv` in the runs bucket,
4. with --create-job: start a LambdaInvoke job (schema 2.0, no confirmation) that runs the backfill enqueue
   Lambda for every row; the job's `spec_version` argument tells the Lambda which thumbnail spec to enqueue.

Usage: python tools/backfill_manifest.py --env dev --spec 2 [--create-job [--wait 900]] [--dry-run]
Prints one JSON object on stdout (job name, manifest URI, object count, job id); progress goes to stderr.
Stack output `backfill` = {function_arn, batch_role_arn, batch_prefix}; --function-arn/--role-arn override it.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import boto3

from uc15 import stack_outputs

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

DEFAULT_BATCH_PREFIX = (
    "batch"  # contract §2: batch/manifests, batch/reports (off the CDN, which serves runs/*)
)
UPLOADS_PREFIX = "uploads/"
MANIFEST_FORMAT = "S3BatchOperations_CSV_20180820"
REPORT_FORMAT = "Report_CSV_20180820"
INVOCATION_SCHEMA = "2.0"
JOB_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{2,62}$")
TERMINAL_STATUSES = frozenset({"Complete", "Failed", "Cancelled"})
SPEC_MAX = 1000
JOB_PRIORITY = 10


def log(message: str) -> None:
    sys.stderr.write(f"[backfill_manifest {time.strftime('%H:%M:%S')}] {message}\n")


def latest_versions(s3: S3Client, bucket: str, prefix: str = UPLOADS_PREFIX) -> Iterator[tuple[str, str]]:
    """(key, version_id) of the current version of every key under `prefix`.

    A key whose newest entry is a delete marker has no current version in `Versions`: deleted images drop out.
    Folder placeholders (keys ending in '/') are skipped too: the worker has nothing to process there.
    """
    paginator = s3.get_paginator("list_object_versions")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for version in page.get("Versions", []):
            key = version["Key"]
            if version["IsLatest"] and not key.endswith("/"):
                yield key, version["VersionId"]


def manifest_csv(bucket: str, rows: list[tuple[str, str]]) -> str:
    """Headerless CSV `bucket,key,versionId`; keys are URL-encoded (the Lambda decodes with unquote_plus)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    for key, version_id in rows:
        writer.writerow([bucket, quote(key, safe="/"), version_id])
    return out.getvalue()


def default_job_name(spec_version: int, now: datetime | None = None) -> str:
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dt%H%M%Sz")
    return f"backfill-v{spec_version}-{stamp}"


def manifest_key(batch_prefix: str, job_name: str) -> str:
    return f"{batch_prefix.strip('/')}/manifests/{job_name}.csv"


def upload_manifest(s3: S3Client, bucket: str, key: str, body: str) -> str:
    """Put the manifest; return its ETag without quotes (Batch Operations pins the manifest by ETag)."""
    etag = s3.put_object(Bucket=bucket, Key=key, Body=body.encode(), ContentType="text/csv")["ETag"]
    return etag.strip('"')


@dataclass(frozen=True)
class JobSpec:
    account_id: str
    job_name: str
    function_arn: str
    role_arn: str
    spec_version: int
    runs_bucket: str
    manifest_key: str
    manifest_etag: str
    batch_prefix: str
    idempotency_key: str


def job_request(spec: JobSpec) -> dict[str, Any]:
    """Arguments of s3control create_job: LambdaInvoke schema 2.0, started at once (no confirmation step)."""
    return {
        "AccountId": spec.account_id,
        "ConfirmationRequired": False,
        "Operation": {
            "LambdaInvoke": {
                "FunctionArn": spec.function_arn,
                "InvocationSchemaVersion": INVOCATION_SCHEMA,
                "UserArguments": {"spec_version": str(spec.spec_version)},
            }
        },
        "Manifest": {
            "Spec": {"Format": MANIFEST_FORMAT, "Fields": ["Bucket", "Key", "VersionId"]},
            "Location": {
                "ObjectArn": f"arn:aws:s3:::{spec.runs_bucket}/{spec.manifest_key}",
                "ETag": spec.manifest_etag,
            },
        },
        "Report": {
            "Bucket": f"arn:aws:s3:::{spec.runs_bucket}",
            "Format": REPORT_FORMAT,
            "Enabled": True,
            "Prefix": f"{spec.batch_prefix.strip('/')}/reports",
            "ReportScope": "AllTasks",
        },
        "Priority": JOB_PRIORITY,
        "RoleArn": spec.role_arn,
        "Description": f"UC15 backfill to thumbnail spec v{spec.spec_version} ({spec.job_name})"[:256],
        "ClientRequestToken": spec.idempotency_key,
    }


def wait_for_job(
    s3control: Any, account_id: str, job_id: str, timeout_s: int, interval_s: float = 10
) -> dict[str, Any]:
    """Poll describe_job until the job is terminal or the timeout passes; returns the last `Job`."""
    deadline = time.monotonic() + timeout_s
    while True:
        job: dict[str, Any] = s3control.describe_job(AccountId=account_id, JobId=job_id)["Job"]
        progress = job.get("ProgressSummary", {})
        log(
            f"job {job_id}: {job.get('Status')}, {progress.get('NumberOfTasksSucceeded', 0)} succeeded, "
            f"{progress.get('NumberOfTasksFailed', 0)} failed of {progress.get('TotalNumberOfTasks', 0)}"
        )
        if job.get("Status") in TERMINAL_STATUSES or time.monotonic() >= deadline:
            return job
        time.sleep(interval_s)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--env", default="dev")
    parser.add_argument(
        "--spec", type=int, required=True, help="thumbnail spec version to backfill to (2 adds xl)"
    )
    parser.add_argument(
        "--job", help="job name (default backfill-v<spec>-<utc timestamp>); [a-z0-9-], 3-63 chars"
    )
    parser.add_argument(
        "--prefix", default=UPLOADS_PREFIX, help="originals prefix to list (default uploads/)"
    )
    parser.add_argument("--limit", type=int, default=0, help="only the first N objects (0 = all)")
    parser.add_argument("--dry-run", action="store_true", help="list and count only; upload nothing")
    parser.add_argument(
        "--create-job", action="store_true", help="create the Batch Operations job (starts at once)"
    )
    parser.add_argument(
        "--wait", type=int, default=0, help="with --create-job: seconds to wait for the job to finish"
    )
    parser.add_argument(
        "--function-arn", help="enqueue Lambda ARN (default: stack output backfill.function_arn)"
    )
    parser.add_argument(
        "--role-arn", help="Batch Operations role ARN (default: stack output backfill.batch_role_arn)"
    )
    args = parser.parse_args(argv)
    if not 1 <= args.spec <= SPEC_MAX:
        parser.error(f"--spec must be 1..{SPEC_MAX}")
    if args.job is not None and not JOB_NAME.match(args.job):
        parser.error("--job must match [a-z0-9][a-z0-9-]{2,62}")
    if args.limit < 0 or args.wait < 0:
        parser.error("--limit and --wait must not be negative")
    if args.dry_run and args.create_job:
        parser.error("--dry-run uploads no manifest, so it cannot create a job")
    if not args.prefix.startswith(UPLOADS_PREFIX):
        parser.error(f"--prefix must start with {UPLOADS_PREFIX}")
    return args


def collect(s3: S3Client, bucket: str, prefix: str, limit: int) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for row in latest_versions(s3, bucket, prefix):
        rows.append(row)
        if limit and len(rows) >= limit:
            break
    return rows


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    out = stack_outputs(args.env)
    originals, runs = out["bucket_names"]["originals"], out["bucket_names"]["runs"]
    backfill: dict[str, str] = out.get("backfill") or {}
    batch_prefix = backfill.get("batch_prefix", DEFAULT_BATCH_PREFIX)
    s3: S3Client = boto3.client("s3")

    rows = collect(s3, originals, args.prefix, args.limit)
    job_name = args.job or default_job_name(args.spec)
    summary: dict[str, Any] = {
        "job_name": job_name,
        "spec_version": args.spec,
        "objects": len(rows),
        "dry_run": args.dry_run,
    }
    log(f"{len(rows)} current object version(s) under s3://{originals}/{args.prefix}")
    if not rows:
        sys.stderr.write("nothing to backfill: Batch Operations rejects an empty manifest\n")
        sys.stdout.write(json.dumps(summary) + "\n")
        return 2
    if args.dry_run:
        sys.stdout.write(json.dumps(summary) + "\n")
        return 0

    key = manifest_key(batch_prefix, job_name)
    etag = upload_manifest(s3, runs, key, manifest_csv(originals, rows))
    summary |= {"manifest": f"s3://{runs}/{key}", "manifest_etag": etag}
    log(f"manifest uploaded: {summary['manifest']}")

    code = 0
    if args.create_job:
        function_arn = args.function_arn or backfill.get("function_arn")
        role_arn = args.role_arn or backfill.get("batch_role_arn")
        if not function_arn or not role_arn:
            sys.stderr.write(
                "no backfill function/role: apply the backfill module or pass --function-arn/--role-arn\n"
            )
            return 2
        account_id = boto3.client("sts").get_caller_identity()["Account"]
        s3control: Any = boto3.client("s3control")
        request = job_request(
            JobSpec(
                account_id=account_id,
                job_name=job_name,
                function_arn=function_arn,
                role_arn=role_arn,
                spec_version=args.spec,
                runs_bucket=runs,
                manifest_key=key,
                manifest_etag=etag,
                batch_prefix=batch_prefix,
                idempotency_key=str(uuid.uuid4()),
            )
        )
        job_id: str = s3control.create_job(**request)["JobId"]
        summary |= {
            "job_id": job_id,
            "report_prefix": f"s3://{runs}/{request['Report']['Prefix']}/job-{job_id}/",
        }
        log(f"job created: {job_id}")
        if args.wait:
            job = wait_for_job(s3control, account_id, job_id, args.wait)
            progress = job.get("ProgressSummary", {})
            summary |= {
                "status": job.get("Status"),
                "tasks_total": progress.get("TotalNumberOfTasks", 0),
                "tasks_succeeded": progress.get("NumberOfTasksSucceeded", 0),
                "tasks_failed": progress.get("NumberOfTasksFailed", 0),
            }
            if job.get("Status") != "Complete" or progress.get("NumberOfTasksFailed", 0) > 0:
                code = 1
    sys.stdout.write(json.dumps(summary) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
