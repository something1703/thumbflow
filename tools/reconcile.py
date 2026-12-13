"""Reconcile a run: nothing accepted may be lost (docs/phases/phase-5 5A.4, experiments protocol step 7).

  lost = accepted - (done + rejected + in_dlq + failed)
`accepted` comes from the client log (what the server acknowledged), the rest from the ledger (by_run, with
consistent GetItem for stragglers) and from a non-destructive peek at the DLQs (visibility 30 s,
nothing deleted, every message released again). Every DONE image must have every output of its spec
version in S3 (HeadObject, parallel). Exit code: 0 PASS, 1 loss or missing output, 2 could not evaluate
(e.g. no client log).
Result: runs/<run_id>/reconcile.json (local and runs bucket).

Usage: python tools/reconcile.py check --env dev --run-id e2-burst-01 [--ledger-as-accepted] [--no-upload]
       python tools/reconcile.py redrive --env dev --lane live [--no-mark]   (DLQ -> source, watches the task)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from runlib import (
    IMAGE_PREFIX_RE,
    Targets,
    fetch_ledger,
    load_client_log,
    plain,
    put_json,
    resolve_targets,
    run_dir,
    run_key,
    validate_run_id,
)
from runlib import log as _log

SPEC_OUTPUTS = {1: ("sm", "md", "lg"), 2: ("sm", "md", "lg", "xl")}
FORMATS = ("webp", "jpg")
SAMPLE_LIMIT = 50
DLQ_POLL_WAIT_S = 1  # long-poll per receive; an empty queue costs max_empty_polls x this


def log(message: str) -> None:
    _log("reconcile", message)


def expected_outputs(spec_version: int) -> list[str]:
    """Output names of a thumbnail spec (contract section 3): variants x formats."""
    variants = SPEC_OUTPUTS.get(spec_version, SPEC_OUTPUTS[max(SPEC_OUTPUTS)])
    return [f"{variant}.{fmt}" for variant in variants for fmt in FORMATS]


def lost_count(accepted: int, done: int, rejected: int, in_dlq: int, failed: int) -> int:
    """The acceptance formula, verbatim from the brief for experiments."""
    return accepted - (done + rejected + in_dlq + failed)


def image_ids_from_body(body: str) -> list[str]:
    """Image ids named by a queue message body (S3 event, GuardDuty result or backfill message)."""
    from urllib.parse import unquote_plus

    try:
        document = json.loads(body)
    except ValueError:
        return list(dict.fromkeys(IMAGE_PREFIX_RE.findall(unquote_plus(body))))
    keys: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for name, value in node.items():
                if name in ("key", "objectKey") and isinstance(value, str):
                    keys.append(value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(document)
    found: list[str] = []
    for key in keys:
        found += IMAGE_PREFIX_RE.findall(unquote_plus(key))
    return list(dict.fromkeys(found))


# --- classification -------------------------------------------------------------------------------


@dataclass
class Classification:
    done: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    in_dlq: list[str] = field(default_factory=list)
    lost: dict[str, str] = field(default_factory=dict)  # image id -> why it is unaccounted for

    @property
    def lost_by_reason(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for reason in self.lost.values():
            out[reason] = out.get(reason, 0) + 1
        return out


def classify(accepted_ids: Iterable[str], status_by_id: dict[str, str], dlq_ids: set[str]) -> Classification:
    """Every accepted id lands in exactly one bucket. A terminal ledger status wins over a DLQ copy."""
    result = Classification()
    buckets = {"DONE": result.done, "REJECTED": result.rejected, "FAILED": result.failed}
    for image_id in dict.fromkeys(accepted_ids):
        status = status_by_id.get(image_id)
        if status in buckets:
            buckets[status].append(image_id)
        elif image_id in dlq_ids:
            result.in_dlq.append(image_id)
        elif status is None:
            result.lost[image_id] = "missing_from_ledger"
        else:
            result.lost[image_id] = f"stuck_{status.lower()}"
    return result


# --- DLQ peek -------------------------------------------------------------------------------------


def peek_dlq(sqs: Any, url: str, visibility_s: int = 30, max_empty_polls: int = 3) -> list[dict[str, Any]]:
    """Read every DLQ message without deleting any: receive (hidden for visibility_s), then release."""
    seen: dict[str, dict[str, Any]] = {}
    handles: dict[str, str] = {}
    empty = 0
    try:
        while empty < max_empty_polls:
            response = sqs.receive_message(
                QueueUrl=url,
                MaxNumberOfMessages=10,
                VisibilityTimeout=visibility_s,
                WaitTimeSeconds=DLQ_POLL_WAIT_S,
            )
            messages = response.get("Messages", [])
            empty = empty + 1 if not messages else 0
            for message in messages:
                handles[message["MessageId"]] = message["ReceiptHandle"]
                seen.setdefault(
                    message["MessageId"],
                    {
                        "message_id": message["MessageId"],
                        "body": message["Body"],
                        "ids": image_ids_from_body(message["Body"]),
                    },
                )
    finally:
        entries = [
            {"Id": str(i), "ReceiptHandle": handle, "VisibilityTimeout": 0}
            for i, handle in enumerate(handles.values())
        ]
        for i in range(0, len(entries), 10):
            sqs.change_message_visibility_batch(QueueUrl=url, Entries=entries[i : i + 10])
    return list(seen.values())


# --- outputs --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class OutputCheck:
    image_id: str
    name: str
    key: str
    expected_bytes: int | None


def plan_output_checks(
    done_items: Iterable[dict[str, Any]],
) -> tuple[list[OutputCheck], list[dict[str, Any]]]:
    """HEAD checks for every output of every DONE image, plus problems visible in the ledger alone."""
    checks: list[OutputCheck] = []
    problems: list[dict[str, Any]] = []
    for item in done_items:
        image_id, spec = str(item["image_id"]), int(item.get("spec_version") or 1)
        outputs: dict[str, Any] = item.get("outputs") or {}
        for name in expected_outputs(spec):
            entry = outputs.get(name)
            if entry is None:
                problems.append({"image_id": image_id, "problem": "missing_variant", "output": name})
                continue
            expected_key = f"t/{image_id}/v{spec}/{name}"
            if entry.get("key") != expected_key:
                problems.append(
                    {"image_id": image_id, "problem": "key_mismatch", "output": name, "key": entry.get("key")}
                )
            checks.append(
                OutputCheck(image_id, name, str(entry.get("key") or expected_key), entry.get("bytes"))
            )
    return checks, problems


def head_one(s3: Any, bucket: str, check: OutputCheck) -> dict[str, Any] | None:
    """None when the object exists with the recorded size, else a problem record."""
    try:
        head = s3.head_object(Bucket=bucket, Key=check.key)
    except Exception as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", type(exc).__name__)
        return {"image_id": check.image_id, "problem": "missing_object", "output": check.name, "error": code}
    if check.expected_bytes is not None and int(head["ContentLength"]) != int(check.expected_bytes):
        return {
            "image_id": check.image_id,
            "problem": "size_mismatch",
            "output": check.name,
            "expected": int(check.expected_bytes),
            "actual": int(head["ContentLength"]),
        }
    return None


def verify_outputs(
    s3: Any, bucket: str, checks: list[OutputCheck], workers: int = 32
) -> list[dict[str, Any]]:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda c: head_one(s3, bucket, c), checks))
    return [r for r in results if r is not None]


# --- the check ------------------------------------------------------------------------------------


def ledger_status(table: Any, run_id: str, accepted: list[str]) -> dict[str, dict[str, Any]]:
    """Ledger items by id: the by_run index first, then consistent GetItem for anything not terminal there."""
    items = {
        i["image_id"]: i
        for i in fetch_ledger(table, run_id, ["image_id", "status", "spec_version", "outputs", "reason_code"])
    }
    stale = [i for i in accepted if items.get(i, {}).get("status") not in ("DONE", "REJECTED", "FAILED")]
    for image_id in stale:
        item = table.get_item(Key={"image_id": image_id}, ConsistentRead=True).get("Item")
        if item:
            items[image_id] = plain(item)
    return items


@dataclass(frozen=True)
class Aws:
    sqs: Any
    s3: Any
    table: Any


def reconcile(
    targets: Targets, aws: Aws, run_id: str, *, ledger_as_accepted: bool = False
) -> dict[str, Any] | None:
    """The reconcile.json document, or None when there is no client log to compare with."""
    sqs, s3, table = aws.sqs, aws.s3, aws.table
    client = load_client_log(run_id, s3, targets.runs_bucket)
    if client is None and not ledger_as_accepted:
        return None
    ledger = ledger_status(table, run_id, client.accepted_ids if client else [])
    if client is not None:
        accepted, source = client.accepted_ids, "client_log"
    else:
        accepted, source = list(ledger), "ledger"
        log("WARNING no client log: accepted = ledger items; uploads missing from the ledger go undetected")
    dlq_messages = {lane: peek_dlq(sqs, url) for lane, url in targets.dlq_urls.items()}
    dlq_ids = {i for messages in dlq_messages.values() for m in messages for i in m["ids"]}
    status_by_id = {i: str(item.get("status")) for i, item in ledger.items()}
    result = classify(accepted, status_by_id, dlq_ids)
    checks, problems = plan_output_checks(ledger[i] for i in result.done)
    problems += verify_outputs(s3, targets.thumbnails_bucket, checks)
    lost = lost_count(
        len(set(accepted)), len(result.done), len(result.rejected), len(result.in_dlq), len(result.failed)
    )
    if lost != len(result.lost):
        raise AssertionError(f"classification is inconsistent: formula {lost} vs {len(result.lost)} ids")
    accepted_set = set(accepted)
    known = {str(r.get("image_id")) for r in (client.records if client else [])}
    return {
        "schema": 1,
        "run_id": run_id,
        "checked_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": "PASS" if lost == 0 and not problems else "FAIL",
        "accepted": len(accepted_set),
        "accepted_source": source,
        "client": {
            "records": len(client.records) if client else 0,
            "rejected_at_edge": client.count("rejected_edge") if client else 0,
            "errors": client.count("error") if client else 0,
            "malformed_lines": client.malformed if client else 0,
        },
        "done": len(result.done),
        "rejected": len(result.rejected),
        "in_dlq": len(result.in_dlq),
        "failed": len(result.failed),
        "lost": lost,
        "lost_by_reason": result.lost_by_reason,
        "lost_ids": dict(list(result.lost.items())[:SAMPLE_LIMIT]),
        "outputs": {
            "images_checked": len(result.done),
            "objects_checked": len(checks),
            "problem_count": len(problems),
            "problems": problems[:SAMPLE_LIMIT],
        },
        "dlq": {
            lane: {
                "messages": len(messages),
                "image_ids": [i for m in messages for i in m["ids"]][:SAMPLE_LIMIT],
                "unparsed": sum(1 for m in messages if not m["ids"]),
            }
            for lane, messages in dlq_messages.items()
        },
        "ledger_not_in_client_log": sorted(set(ledger) - accepted_set - known)[:SAMPLE_LIMIT]
        if client
        else [],
    }


# --- redrive --------------------------------------------------------------------------------------


def mark_failed(table: Any, image_ids: Iterable[str]) -> int:
    """Contract section 6: mark images whose message reached the DLQ as FAILED so a redrive can claim them."""
    marked = 0
    for image_id in image_ids:
        try:
            table.update_item(
                Key={"image_id": image_id},
                UpdateExpression=(
                    "SET #s = :failed, reason_code = :code, reason_detail = :detail, updated_at = :now, "
                    "version = if_not_exists(version, :zero) + :one"
                ),
                ConditionExpression="#s = :processing",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":failed": "FAILED",
                    ":processing": "PROCESSING",
                    ":code": "MAX_RECEIVES",
                    ":detail": "message moved to the DLQ after maxReceiveCount receives",
                    ":now": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                    ":zero": 0,
                    ":one": 1,
                },
            )
            marked += 1
        except table.meta.client.exceptions.ConditionalCheckFailedException:
            continue
    return marked


def run_redrive(args: argparse.Namespace, targets: Targets) -> int:
    import boto3

    sqs = boto3.client("sqs")
    table = boto3.resource("dynamodb").Table(targets.table_name)
    dlq_url = targets.dlq_urls[args.lane]
    arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    if not args.no_mark:
        ids = [i for m in peek_dlq(sqs, dlq_url) for i in m["ids"]]
        log(f"marked {mark_failed(table, ids)} of {len(ids)} DLQ images as FAILED")
    task = sqs.start_message_move_task(SourceArn=arn)["TaskHandle"]
    log(f"started message move task from {arn}")
    while True:
        moves = sqs.list_message_move_tasks(SourceArn=arn, MaxResults=1)["Results"]
        state = moves[0] if moves else {}
        status = state.get("Status", "UNKNOWN")
        log(
            f"{status}: moved {state.get('ApproximateNumberOfMessagesMoved', 0)} "
            f"of {state.get('ApproximateNumberOfMessagesToMove', '?')}"
        )
        if status != "RUNNING":
            sys.stdout.write(json.dumps({"task": task, **plain(state)}, indent=2, default=str) + "\n")
            return 0 if status == "COMPLETED" else 1
        time.sleep(5)


# --- command line ---------------------------------------------------------------------------------


def run_check(args: argparse.Namespace, targets: Targets) -> int:
    import boto3

    sqs, s3 = boto3.client("sqs"), boto3.client("s3")
    table = boto3.resource("dynamodb").Table(targets.table_name)
    document = reconcile(
        targets, Aws(sqs, s3, table), args.run_id, ledger_as_accepted=args.ledger_as_accepted
    )
    if document is None:
        log("no client log (runs/<run_id>/client.jsonl) - run loadgen first, or pass --ledger-as-accepted")
        return 2
    folder = run_dir(args.run_id)
    (folder / "reconcile.json").write_text(json.dumps(document, indent=2) + "\n")
    if not args.no_upload:
        put_json(s3, targets.runs_bucket, run_key(args.run_id, "reconcile.json"), document)
    sys.stdout.write(json.dumps(document, indent=2) + "\n")
    log(f"{document['verdict']}: accepted {document['accepted']}, lost {document['lost']}")
    return 0 if document["verdict"] == "PASS" else 1


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="lost = accepted - (done + rejected + in_dlq + failed)")
    check.add_argument("--env", default="dev")
    check.add_argument("--run-id", required=True)
    check.add_argument("--ledger-as-accepted", action="store_true", help="no client log: trust the ledger")
    check.add_argument("--no-upload", action="store_true")
    redrive = sub.add_parser("redrive", help="move a lane's DLQ messages back to its source queue")
    redrive.add_argument("--env", default="dev")
    redrive.add_argument("--lane", default="live", choices=["live", "backfill"])
    redrive.add_argument("--no-mark", action="store_true", help="do not mark the DLQ images FAILED first")
    args = parser.parse_args(argv)
    if args.command == "check":
        validate_run_id(args.run_id)
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    targets = resolve_targets(args.env)
    return run_check(args, targets) if args.command == "check" else run_redrive(args, targets)


if __name__ == "__main__":
    sys.exit(main())
