"""Container health check: `python -m thumbnailer.health` exits 0 while the main loop is alive.

The runner touches the heartbeat file on every loop iteration (empty receives included); a file older than
60 s means the loop is stuck, so ECS marks the task unhealthy and replaces it.
"""

from __future__ import annotations

import os
import sys
import time

MAX_AGE_S = 60.0


def healthy(path: str, now: float | None = None, max_age_s: float = MAX_AGE_S) -> bool:
    try:
        age = (now if now is not None else time.time()) - os.stat(path).st_mtime
    except OSError:
        return False
    return age < max_age_s


def main() -> int:
    return 0 if healthy(os.environ.get("HEARTBEAT_FILE", "/tmp/heartbeat")) else 1  # noqa: S108


if __name__ == "__main__":
    sys.exit(main())
