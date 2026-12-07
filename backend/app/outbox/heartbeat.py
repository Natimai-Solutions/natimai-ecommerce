"""Liveness heartbeat of the outbox health-check scheduler.

The scheduler touches a file after every cycle, whatever the outbox status;
the container's Docker healthcheck runs this file as a script
(``python app/outbox/heartbeat.py``) and fails only when the heartbeat is
missing or too old, i.e. when the scheduler loop is dead or stuck.

The container is not reported unhealthy when the outbox itself is: restarting
it never fixed Redis or the database, and the scheduler already alerts the
operator on every status change. Before, the healthcheck re-ran the whole
outbox check in a new Python process (the full application imported, under
the container's 0.2 CPU / 256 MB), and a bug in that check made the
container unhealthy for ever, restarted every few minutes by the autoheal.

This module imports nothing from ``app`` (standard library only): run as a
script, it costs a bare Python start-up.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

#: Where the scheduler writes its heartbeat (the container's /tmp).
HEARTBEAT_FILE_ENV = "HEALTH_HEARTBEAT_FILE"
DEFAULT_HEARTBEAT_FILE = "/tmp/outbox-health-heartbeat"
#: Same variable, same default as ``app.outbox.health_scheduler``.
INTERVAL_ENV = "HEALTH_CHECK_INTERVAL"
DEFAULT_INTERVAL_SECONDS = 300
#: Room for one cycle's own duration (a check waiting on a slow database or
#: Redis, connection retries) on top of the sleep between two cycles.
CHECK_GRACE_SECONDS = 300


def heartbeat_path() -> Path:
    """The heartbeat file of this container."""
    return Path(os.environ.get(HEARTBEAT_FILE_ENV) or DEFAULT_HEARTBEAT_FILE)


def check_interval_seconds() -> int:
    """``HEALTH_CHECK_INTERVAL`` as the scheduler reads it (default 300 s)."""
    raw = os.environ.get(INTERVAL_ENV, "")
    try:
        return int(raw) if raw.strip() else DEFAULT_INTERVAL_SECONDS
    except ValueError:
        return DEFAULT_INTERVAL_SECONDS


def max_age_seconds(interval: int | None = None) -> int:
    """Oldest heartbeat still meaning "alive": one interval plus a check."""
    if interval is None:
        interval = check_interval_seconds()
    return max(interval, 0) + CHECK_GRACE_SECONDS


def beat(path: Path | None = None) -> None:
    """Record that the scheduler loop is alive (never raises)."""
    target = path or heartbeat_path()
    try:
        target.touch()
        # touch() leaves the mtime alone on some filesystems when the file
        # exists already; set it explicitly.
        os.utime(target)
    except OSError:
        # A heartbeat that cannot be written makes the container unhealthy,
        # which is the right signal; the scheduler itself keeps running.
        pass


def is_fresh(
    path: Path | None = None,
    *,
    max_age: int | None = None,
    now: float | None = None,
) -> bool:
    """Whether the heartbeat exists and is at most ``max_age`` seconds old."""
    target = path or heartbeat_path()
    limit = max_age_seconds() if max_age is None else max_age
    try:
        mtime = target.stat().st_mtime
    except OSError:
        return False
    current = time.time() if now is None else now
    return current - mtime <= limit


def main() -> int:
    """Docker healthcheck entry point: 0 alive, 1 dead or stuck."""
    path = heartbeat_path()
    if is_fresh(path):
        return 0
    print(
        f"outbox health scheduler heartbeat {path} missing or older than "
        f"{max_age_seconds()} s",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
