"""ECS task scale-in protection through the agent endpoint; a no-op outside ECS.

Protection is turned on while the task has work so a scale-in never picks a busy task, and off after two
consecutive empty receives. Calls are rate-limited to one per 10 s.
"""

from __future__ import annotations

import json
import time
import urllib.request
from collections.abc import Callable

from thumbnailer import logging as jlog

log = jlog.get(__name__)
MIN_INTERVAL_S = 10.0
RENEW_BEFORE_S = 180.0


class TaskProtection:
    def __init__(
        self,
        agent_uri: str | None,
        minutes: int,
        clock: Callable[[], float] = time.monotonic,
        send: Callable[[str, bytes], None] | None = None,
    ) -> None:
        self._url = f"{agent_uri}/task-protection/v1/state" if agent_uri else None
        self._minutes = minutes
        self._clock = clock
        self._send = send or self._http_put
        self._enabled_until: float | None = None
        self._last_call = -MIN_INTERVAL_S
        self._empty_receives = 0

    @property
    def enabled(self) -> bool:
        return self._enabled_until is not None and self._enabled_until > self._clock()

    @staticmethod
    def _http_put(url: str, body: bytes) -> None:
        if not url.startswith("http://"):
            raise ValueError("ECS agent URI must be link-local http")
        request = urllib.request.Request(  # noqa: S310 - scheme checked above
            url, data=body, method="PUT", headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=3) as response:  # noqa: S310 - scheme checked above
            payload = json.loads(response.read() or b"{}")
            if payload.get("failure") or payload.get("error"):
                raise RuntimeError(f"task protection refused: {payload}")

    def _call(self, enable: bool) -> bool:
        now = self._clock()
        if self._url is None or now - self._last_call < MIN_INTERVAL_S:
            return False
        self._last_call = now
        body: dict[str, object] = {"ProtectionEnabled": enable}
        if enable:
            body["ExpiresInMinutes"] = self._minutes
        try:
            self._send(self._url, json.dumps(body).encode())
        except Exception:
            log.exception("task_protection_failed", enable=enable)
            return False
        self._enabled_until = now + self._minutes * 60 if enable else None
        log.info("task_protection", enabled=enable, minutes=self._minutes if enable else 0)
        return True

    def on_receive(self, count: int, in_flight: int) -> None:
        if count > 0:
            self._empty_receives = 0
            remaining = (self._enabled_until or 0) - self._clock()
            if remaining < RENEW_BEFORE_S:
                self._call(True)
            return
        self._empty_receives += 1
        if self._empty_receives >= 2 and in_flight == 0 and self._enabled_until is not None:
            self._call(False)

    def release(self) -> None:
        if self._enabled_until is not None:
            self._last_call = -MIN_INTERVAL_S  # shutdown: always allowed
            self._call(False)
