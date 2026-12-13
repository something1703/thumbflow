"""Heartbeat, task protection, task metadata, health check, entry point."""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from tests.harness import World, make_world
from thumbnailer import health, taskinfo
from thumbnailer.heartbeat import Heartbeat
from thumbnailer.ledger import Ledger
from thumbnailer.protection import TaskProtection


@pytest.fixture
def world(aws: None, tmp_path: Path) -> World:
    return make_world(tmp_path)


# ------------------------------------------------------------------ heartbeat
def test_heartbeat_extends_visibility_and_lease(world: World) -> None:
    world.send("{}")
    msg = world.receive()[0]
    ledger = Ledger(world.table, 90_000)
    world.table.put_item(Item={"image_id": "img", "status": "PROCESSING", "lease_owner": "me", "lease_expires_at": 1})
    hb = Heartbeat(world.sqs, world.queue_url, ledger, 30, 120, threading.Event())
    hb.track(msg["ReceiptHandle"], msg["MessageId"])
    hb.attach(msg["ReceiptHandle"], "img", "me")
    hb.beat()
    assert world.item("img")["lease_expires_at"] > time.time() * 1000 + 80_000
    hb.detach(msg["ReceiptHandle"])
    hb.untrack(msg["ReceiptHandle"])
    assert hb.held() == 0


def test_heartbeat_marks_lost_lease_and_stale_handle(world: World) -> None:
    world.send("{}")
    msg = world.receive()[0]
    hb = Heartbeat(world.sqs, world.queue_url, Ledger(world.table, 90_000), 30, 120, threading.Event())
    lease = hb.track(msg["ReceiptHandle"], msg["MessageId"])
    hb.attach(msg["ReceiptHandle"], "nobody", "me")  # no ledger item -> lease not ours
    hb.beat()
    assert lease.lost
    stale = hb.track("bogus-handle", "m2")
    hb.beat()
    assert stale.lost


def test_heartbeat_frozen_does_nothing_and_thread_stops(world: World) -> None:
    frozen = threading.Event()
    frozen.set()
    calls: list[Any] = []

    class Spy:
        def change_message_visibility(self, **kw: Any) -> None:
            calls.append(kw)

    hb = Heartbeat(Spy(), "q", Ledger(world.table, 1), 0.01, 120, frozen)  # type: ignore[arg-type]
    hb.track("h", "m")
    hb.start()
    time.sleep(0.05)
    hb.stop()
    assert calls == []
    frozen.clear()
    hb.beat()
    assert len(calls) == 1


# ------------------------------------------------------------------ task protection
class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_protection_lifecycle() -> None:
    clock, sent = Clock(), []
    p = TaskProtection("http://agent", 10, clock=clock, send=lambda url, body: sent.append(json.loads(body)))
    p.on_receive(3, in_flight=0)
    assert sent == [{"ProtectionEnabled": True, "ExpiresInMinutes": 10}] and p.enabled
    clock.t += 5
    p.on_receive(2, in_flight=2)  # plenty of protection left: no call
    clock.t += 500
    p.on_receive(1, in_flight=1)  # < 3 min left: renew
    assert len(sent) == 2
    clock.t += 20
    p.on_receive(0, in_flight=0)
    assert len(sent) == 2  # one empty receive is not enough
    p.on_receive(0, in_flight=0)
    assert sent[-1] == {"ProtectionEnabled": False} and not p.enabled


def test_protection_rate_limited_and_busy_not_disabled() -> None:
    clock, sent = Clock(), []
    p = TaskProtection("http://agent", 10, clock=clock, send=lambda url, body: sent.append(body))
    p.on_receive(1, in_flight=0)
    clock.t += 1
    p.on_receive(0, in_flight=1)
    p.on_receive(0, in_flight=1)  # work still in flight: keep protection
    assert len(sent) == 1
    p.release()  # shutdown bypasses the rate limit
    assert len(sent) == 2 and not p.enabled
    p.release()  # already off: no call
    assert len(sent) == 2


def test_protection_noop_outside_ecs_and_failure_tolerated() -> None:
    p = TaskProtection(None, 10)
    p.on_receive(5, in_flight=0)
    assert not p.enabled

    def boom(url: str, body: bytes) -> None:
        raise RuntimeError("agent down")

    q = TaskProtection("http://agent", 10, send=boom)
    q.on_receive(5, in_flight=0)
    assert not q.enabled


def test_protection_http_put_refuses_non_http() -> None:
    with pytest.raises(ValueError, match="link-local"):
        TaskProtection._http_put("file:///etc/passwd", b"{}")


# ------------------------------------------------------------------ fake ECS agent + metadata endpoint
class Agent(BaseHTTPRequestHandler):
    calls: list[tuple[str, str, bytes]] = []  # noqa: RUF012

    def _reply(self, payload: dict[str, Any]) -> None:
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path.endswith("/task"):
            self._reply(
                {
                    "TaskARN": "arn:aws:ecs:ap-south-1:1:task/uc15-dev/abc123",
                    "Cluster": "uc15-dev",
                    "AvailabilityZone": "ap-south-1b",
                    "LaunchType": "FARGATE",
                }
            )
        else:
            self._reply({"ImageID": "sha256:deadbeef"})

    def do_PUT(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        Agent.calls.append(("PUT", self.path, body))
        self._reply({"protection": {"ProtectionEnabled": True}})

    def log_message(self, *_: Any) -> None:
        pass


@pytest.fixture
def agent() -> Iterator[str]:
    server = HTTPServer(("127.0.0.1", 0), Agent)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_protection_real_http_put(agent: str) -> None:
    p = TaskProtection(agent, 7)
    p.on_receive(1, in_flight=0)
    assert Agent.calls[-1][1] == "/task-protection/v1/state"
    assert json.loads(Agent.calls[-1][2]) == {"ProtectionEnabled": True, "ExpiresInMinutes": 7}


def test_taskinfo_from_metadata_endpoint(agent: str) -> None:
    class FakeECS:
        def describe_tasks(self, cluster: str, tasks: list[str]) -> dict[str, Any]:
            assert cluster == "uc15-dev"
            return {"tasks": [{"capacityProviderName": "FARGATE_SPOT"}]}

    info = taskinfo.discover(agent, FakeECS())  # type: ignore[arg-type]
    assert (info.task_id, info.az, info.capacity, info.image_digest) == (
        "abc123",
        "ap-south-1b",
        "FARGATE_SPOT",
        "sha256:deadbeef",
    )
    assert info.as_fields()["worker_capacity"] == "FARGATE_SPOT"


def test_taskinfo_describe_failure_falls_back_to_launch_type(agent: str) -> None:
    class BrokenECS:
        def describe_tasks(self, **_: Any) -> dict[str, Any]:
            raise RuntimeError("AccessDenied")

    assert taskinfo.discover(agent, BrokenECS()).capacity == "FARGATE"  # type: ignore[arg-type]


def test_taskinfo_local_and_arch(monkeypatch: pytest.MonkeyPatch) -> None:
    info = taskinfo.discover(None, None)
    assert info.task_id.startswith("local-") and info.capacity == "local"
    assert set(info.as_fields()) == {"worker_task", "worker_arch", "worker_capacity"}
    monkeypatch.setattr(taskinfo.platform, "machine", lambda: "aarch64")
    assert taskinfo.machine_arch() == "arm64"
    with pytest.raises(ValueError, match="unexpected metadata URL"):
        taskinfo._get_json("file:///etc/hosts")


# ------------------------------------------------------------------ health check
def test_health(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    beat = tmp_path / "heartbeat"
    assert not health.healthy(str(beat))
    beat.touch()
    assert health.healthy(str(beat))
    assert not health.healthy(str(beat), now=time.time() + 61)
    monkeypatch.setenv("HEARTBEAT_FILE", str(beat))
    assert health.main() == 0
    os.utime(beat, (0, 0))
    assert health.main() == 1


# ------------------------------------------------------------------ entry point
def test_main_wires_everything_and_exits_on_stop(world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from thumbnailer import __main__ as entry
    from thumbnailer.runner import Runner

    for key, value in {
        "QUEUE_URL": world.queue_url,
        "ORIGINALS_BUCKET": "orig",
        "THUMBNAILS_BUCKET": "thumbs",
        "TABLE_NAME": world.table.name,
        "RECEIVE_WAIT_S": "0",
        "CHAOS_HOOKS": "on",
        "HEARTBEAT_FILE": str(tmp_path / "hb"),
        "WORK_DIR": str(tmp_path / "w"),
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(Runner, "run", lambda self: 0)
    assert entry.main() == 0
    monkeypatch.setenv("IMAGE_ENGINE", "pillow")
    assert entry.main() == 0


def test_exit_now_hard_exits_only_with_abandoned_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    from thumbnailer import __main__ as entry

    exits: list[int] = []
    monkeypatch.setattr(entry.os, "_exit", exits.append)
    entry.exit_now(0, 0)
    assert exits == []  # normal path: return and let the interpreter exit
    entry.exit_now(0, 2)
    assert exits == [0]  # do not join job threads that would outlive stopTimeout
