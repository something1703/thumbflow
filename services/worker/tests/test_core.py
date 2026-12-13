"""2.1 config, logging, metrics, ids."""

from __future__ import annotations

import io
import json
import logging
import uuid

import pytest
from pydantic import ValidationError

from thumbnailer import ids
from thumbnailer import logging as jlog
from thumbnailer.config import Settings
from thumbnailer.metrics import UNITS, Metrics

BASE = {"QUEUE_URL": "https://sqs/q", "ORIGINALS_BUCKET": "o", "THUMBNAILS_BUCKET": "t", "TABLE_NAME": "tbl"}


def settings(monkeypatch: pytest.MonkeyPatch, **extra: str) -> Settings:
    for k, v in {**BASE, **extra}.items():
        monkeypatch.setenv(k, v)
    return Settings()  # type: ignore[call-arg]


def test_defaults_match_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    s = settings(monkeypatch)
    assert (s.worker_concurrency, s.vips_concurrency, s.max_bytes, s.max_pixels) == (2, 1, 15_728_640, 50_000_000)
    assert (s.visibility_timeout_s, s.heartbeat_s, s.receive_batch, s.receive_wait_s) == (120, 30, 10, 20)
    assert (s.shutdown_grace_s, s.protection_minutes, s.chaos_hooks, s.lane) == (100, 10, False, "live")


@pytest.mark.parametrize(("raw", "expected"), [("on", True), ("off", False), ("ON", True), ("true", True)])
def test_chaos_hooks_on_off(monkeypatch: pytest.MonkeyPatch, raw: str, expected: bool) -> None:
    assert settings(monkeypatch, CHAOS_HOOKS=raw).chaos_hooks is expected


@pytest.mark.parametrize(
    "extra",
    [
        {"SHUTDOWN_GRACE_S": "110"},
        {"HEARTBEAT_S": "61"},
        {"LANE": "bulk"},
        {"RECEIVE_BATCH": "11"},
        {"IMAGE_ENGINE": "magick"},
    ],
)
def test_invalid_settings_rejected(monkeypatch: pytest.MonkeyPatch, extra: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        settings(monkeypatch, **extra)


def test_missing_required_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in BASE:
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_public_view_hides_platform_uris(monkeypatch: pytest.MonkeyPatch) -> None:
    view = settings(monkeypatch, ECS_AGENT_URI="http://169.254.170.2/x").public_view()
    assert "ecs_agent_uri" not in view
    assert view["queue_url"] == "https://sqs/q"


def test_json_logs_carry_context(capsys: pytest.CaptureFixture[str]) -> None:
    jlog.configure("INFO")
    log = jlog.get("t")
    with jlog.bind(image_id="i-1", message_id="m-1", lane="live"):
        log.info("claimed", attempts=2)
        try:
            raise RuntimeError("boom")
        except RuntimeError:
            log.exception("failed")
    log.debug("hidden")
    log.warning("outside")
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert lines[0] | {"ts": None} == {
        "ts": None,
        "level": "INFO",
        "event": "claimed",
        "image_id": "i-1",
        "message_id": "m-1",
        "lane": "live",
        "attempts": 2,
    }
    assert "RuntimeError: boom" in lines[1]["error"]
    assert lines[2]["event"] == "outside" and "image_id" not in lines[2]
    assert len(lines) == 3
    logging.getLogger().handlers.clear()


def test_emf_document_structure() -> None:
    doc = Metrics("UC15/Pipeline", "live").document("Done", {"ProcessingMs": 812, "BytesIn": 4096}, now_ms=1)
    directive = doc["_aws"]["CloudWatchMetrics"][0]  # type: ignore[index]
    assert doc["_aws"]["Timestamp"] == 1  # type: ignore[index]
    assert directive["Namespace"] == "UC15/Pipeline"
    assert directive["Dimensions"] == [["Lane"], ["Lane", "Outcome"]]
    names = {m["Name"]: m["Unit"] for m in directive["Metrics"]}
    assert names == {"Processed": "Count", "ProcessingMs": "Milliseconds", "BytesIn": "Bytes"}
    # every metric and every dimension referenced by the directive is a top-level member (EMF spec)
    for name in names:
        assert isinstance(doc[name], float)
    assert doc["Lane"] == "live" and doc["Outcome"] == "Done" and doc["Processed"] == 1.0


def test_emf_rejects_unknown_metric_and_emit_never_raises() -> None:
    m = Metrics("UC15/Pipeline", "live", io.StringIO())
    with pytest.raises(ValueError, match="not in the contract"):
        m.document("Done", {"Made-up": 1})
    m.emit("Done", {"Made-up": 1})  # swallowed


def test_emit_writes_one_line_per_call() -> None:
    out = io.StringIO()
    m = Metrics("UC15/Pipeline", "backfill", out)
    m.emit("Duplicate")
    m.emit("Done", {"EndToEndMs": 5})
    lines = out.getvalue().splitlines()
    assert [json.loads(x)["Outcome"] for x in lines] == ["Duplicate", "Done"]
    assert set(UNITS) >= {"Processed", "EndToEndMs"}


def test_uuid7_layout_and_order() -> None:
    a, b = ids.uuid7(1_700_000_000_000), ids.uuid7(1_700_000_000_001)
    ua = uuid.UUID(a)
    assert ua.version == 7 and ua.variant == uuid.RFC_4122
    assert int(a.replace("-", "")[:12], 16) == 1_700_000_000_000
    assert a < b
    assert ids.uuid7() != ids.uuid7()


def test_image_id_from_conforming_key() -> None:
    iid = ids.uuid7()
    assert ids.image_id_for("b", f"uploads/{iid}/original.jpg") == (iid, True)


@pytest.mark.parametrize(
    "key", ["other/x.jpg", "uploads/not-a-uuid-not-a-uuid-not-a-uuid-12/original.jpg", "uploads/abc/original.gif"]
)
def test_non_conforming_key_gets_stable_uuid5(key: str) -> None:
    first, conforms = ids.image_id_for("bucket", key)
    assert not conforms
    assert first == ids.image_id_for("bucket", key)[0] == str(uuid.uuid5(ids.NAMESPACE_UC15, f"bucket/{key}"))


def test_key_helpers_and_run_id() -> None:
    assert ids.originals_key("abc", "png") == "uploads/abc/original.png"
    assert ids.thumbnail_key("abc", 1, "md", "webp") == "t/abc/v1/md.webp"
    assert ids.valid_run_id("e1-steady") == "e1-steady"
    assert ids.valid_run_id("Bad Run!") == "adhoc"
    assert ids.valid_run_id(None) == "adhoc"
