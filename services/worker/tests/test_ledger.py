"""2.3 ledger (02-contracts §6)."""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import Any

import pytest
from botocore.exceptions import ClientError

from thumbnailer.ids import uuid7
from thumbnailer.ledger import Claimed, Contended, Duplicate, Ledger, iso, to_ddb
from thumbnailer.messages import Job

T0 = 1_765_700_000_000
LEASE = 120_000


def job(image_id: str | None = None, spec: int = 1, **kw: Any) -> Job:
    iid = image_id or uuid7()
    return Job(
        image_id=iid,
        bucket="orig",
        key=f"uploads/{iid}/original.jpg",
        version_id="v1",
        etag="e",
        size=10,
        source="s3",
        event_time_ms=T0 - 500,
        spec_version=spec,
        key_conforms=True,
        sent_ts_ms=T0 - 200,
        **kw,
    )


def item(table: Any, image_id: str) -> dict[str, Any]:
    return dict(table.get_item(Key={"image_id": image_id})["Item"])


def test_first_claim_creates_item(table: Any) -> None:
    led, j = Ledger(table, LEASE), job()
    result = led.claim(j, "me", now=T0)
    assert isinstance(result, Claimed) and result.attempts == 1
    it = item(table, j.image_id)
    assert it["status"] == "PROCESSING" and it["lease_owner"] == "me"
    assert it["lease_expires_at"] == T0 + LEASE and it["t_picked"] == T0
    assert it["t_uploaded"] == T0 - 500 and it["t_queued"] == T0 - 200
    assert it["src_version_id"] == "v1" and it["src_bytes"] == 10 and it["version"] == 1
    assert it["created_at"] == iso(T0) and it["lane"] == "live"


def test_second_claim_same_version_is_duplicate_while_leased(table: Any) -> None:
    led, j = Ledger(table, LEASE), job()
    led.claim(j, "a", now=T0)
    assert led.claim(j, "b", now=T0 + 1000) == Duplicate("leased")
    assert led.claim(j, "a", now=T0 + 1000) == Duplicate("leased-by-me")


def test_done_is_duplicate_and_spec_upgrade_reclaims(table: Any) -> None:
    led, j = Ledger(table, LEASE), job()
    led.claim(j, "a", now=T0)
    assert led.complete(j.image_id, "a", {"spec_version": 1, "run_id": "adhoc"}, now=T0 + 10)
    assert led.claim(j, "b", now=T0 + 20) == Duplicate("done")
    upgraded = led.claim(replace(j, spec_version=2), "c", now=T0 + 30)
    assert isinstance(upgraded, Claimed) and upgraded.attempts == 2


def test_expired_lease_can_be_reclaimed(table: Any) -> None:
    led, j = Ledger(table, LEASE), job()
    led.claim(j, "dead", now=T0)
    result = led.claim(j, "alive", now=T0 + LEASE + 1)
    assert isinstance(result, Claimed) and result.attempts == 2
    assert not led.complete(j.image_id, "dead", {}, now=T0 + LEASE + 5)  # the old owner lost the lease


def test_complete_with_wrong_owner_fails(table: Any) -> None:
    led, j = Ledger(table, LEASE), job()
    led.claim(j, "a", now=T0)
    assert not led.complete(j.image_id, "intruder", {"spec_version": 1}, now=T0 + 1)
    assert item(table, j.image_id)["status"] == "PROCESSING"


def test_complete_sets_fields_and_removes_lease(table: Any) -> None:
    led, j = Ledger(table, LEASE), job()
    led.claim(j, "a", now=T0)
    ok = led.complete(
        j.image_id,
        "a",
        {
            "spec_version": 1,
            "megapixels": 12.345678,
            "had_gps": True,
            "outputs": {"md.webp": {"key": "k", "bytes": 5, "w": 1, "h": 2}},
            "run_id": "e1-run",
            "skipped": None,
        },
        now=T0 + 900,
    )
    it = item(table, j.image_id)
    assert ok and it["status"] == "DONE" and it["t_done"] == T0 + 900 and it["version"] == 2
    assert "lease_owner" not in it and "lease_expires_at" not in it and "skipped" not in it
    assert str(it["megapixels"]) == "12.3457" and it["had_gps"] is True and it["run_id"] == "e1-run"
    assert it["outputs"]["md.webp"]["bytes"] == 5


def test_run_id_from_api_is_not_overwritten(table: Any) -> None:
    led, j = Ledger(table, LEASE), job()
    table.put_item(
        Item={
            "image_id": j.image_id,
            "status": "AWAITING_UPLOAD",
            "run_id": "from-api",
            "created_at": iso(T0 - 9000),
            "expires_at": 1,
        }
    )
    led.claim(j, "a", now=T0)
    led.complete(j.image_id, "a", {"spec_version": 1, "run_id": "adhoc"}, now=T0 + 1)
    it = item(table, j.image_id)
    assert it["run_id"] == "from-api" and it["created_at"] == iso(T0 - 9000) and "expires_at" not in it


def test_reject_then_duplicate(table: Any) -> None:
    led, j = Ledger(table, LEASE), job()
    led.claim(j, "a", now=T0)
    assert led.reject(j.image_id, "a", "CORRUPT", "x" * 900, now=T0 + 5)
    it = item(table, j.image_id)
    assert it["status"] == "REJECTED" and it["reason_code"] == "CORRUPT" and len(it["reason_detail"]) == 500
    assert led.claim(j, "b", now=T0 + 10) == Duplicate("rejected")


def test_failed_item_is_reclaimable_after_redrive(table: Any) -> None:
    led, j = Ledger(table, LEASE), job()
    table.put_item(Item={"image_id": j.image_id, "status": "FAILED", "attempts": 3})
    result = led.claim(j, "redrive", now=T0)
    assert isinstance(result, Claimed) and result.attempts == 4


def test_record_retry_releases_lease_for_the_next_delivery(table: Any) -> None:
    led, j = Ledger(table, LEASE), job()
    led.claim(j, "a", now=T0)
    assert led.record_retry(j.image_id, "a", "ThrottlingException", now=T0 + 100)
    assert item(table, j.image_id)["last_error"] == "ThrottlingException"
    assert isinstance(led.claim(j, "b", now=T0 + 101), Claimed)
    assert not led.record_retry(j.image_id, "a", "late", now=T0 + 102)


def test_heartbeat_extends_only_own_lease(table: Any) -> None:
    led, j = Ledger(table, LEASE), job()
    led.claim(j, "a", now=T0)
    assert led.extend(j.image_id, "a", now=T0 + 60_000)
    assert item(table, j.image_id)["lease_expires_at"] == T0 + 60_000 + LEASE
    assert not led.extend(j.image_id, "b", now=T0 + 60_000)
    led.complete(j.image_id, "a", {"spec_version": 1}, now=T0 + 61_000)
    assert not led.extend(j.image_id, "a", now=T0 + 62_000)


def test_guardduty_claim_sets_scan_fields(table: Any) -> None:
    led = Ledger(table, LEASE)
    j = replace(job(), source="guardduty", scan_status="COMPLETED", scan_result="NO_THREATS_FOUND", size=None)
    led.claim(j, "a", now=T0)
    it = item(table, j.image_id)
    assert it["scan_result"] == "NO_THREATS_FOUND" and it["t_scanned"] == T0 - 500 and "t_uploaded" not in it


def test_contended_when_state_changes_between_update_and_get(table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    led, j = Ledger(table, LEASE), job()
    led.claim(j, "a", now=T0)
    real_get = table.get_item

    def expired_get(**kw: Any) -> Any:
        out = real_get(**kw)
        out["Item"]["lease_expires_at"] = 0
        return out

    monkeypatch.setattr(table, "get_item", expired_get)
    assert isinstance(led.claim(j, "b", now=T0 + 1), Contended)


def test_other_errors_propagate(table: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    led, j = Ledger(table, LEASE), job()

    def throttled(**_: Any) -> Any:
        raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "x"}}, "UpdateItem")

    monkeypatch.setattr(table, "update_item", throttled)
    for call in (
        lambda: led.claim(j, "a"),
        lambda: led.extend(j.image_id, "a"),
        lambda: led.complete(j.image_id, "a", {}),
        lambda: led.record_retry(j.image_id, "a", "e"),
    ):
        with pytest.raises(ClientError):
            call()


def test_to_ddb_converts_nested_floats() -> None:
    assert str(to_ddb({"a": [1.5, {"b": 0.1}]})["a"][1]["b"]) == "0.1"


@pytest.mark.parametrize("round_", range(25))
def test_two_threads_racing_exactly_one_wins(real_table: Any, round_: int) -> None:
    """Against DynamoDB Local: the claim condition must serialise concurrent claimers."""
    table = real_table
    led, j = Ledger(table, LEASE), job()
    barrier = threading.Barrier(2)
    results: dict[str, object] = {}

    def racer(owner: str) -> None:
        barrier.wait()
        results[owner] = led.claim(j, owner, now=T0)

    threads = [threading.Thread(target=racer, args=(o,)) for o in ("x", "y")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    winners = [o for o, r in results.items() if isinstance(r, Claimed)]
    assert len(winners) == 1, results
    loser = ({"x", "y"} - set(winners)).pop()
    assert results[loser] == Duplicate("leased")
    assert item(table, j.image_id)["lease_owner"] == winners[0]


def test_reserved_words_in_finish_fields(table: Any) -> None:
    """format/size/name are DynamoDB reserved words; complete() must still work (found end to end)."""
    led, j = Ledger(table, LEASE), job()
    led.claim(j, "a", now=T0)
    assert led.complete(j.image_id, "a", {"format": "jpeg", "size": 1, "name": "n", "spec_version": 1}, now=T0 + 1)
    it = item(table, j.image_id)
    assert (it["format"], it["size"], it["name"]) == ("jpeg", 1, "n")
