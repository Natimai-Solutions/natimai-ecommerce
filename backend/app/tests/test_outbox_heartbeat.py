"""Liveness of the outbox health-check scheduler (container healthcheck).

The container used to be unhealthy whenever the outbox check said "error"
(always, because of a bug), and the autoheal restarted it every few minutes.
It is healthy now as long as the scheduler loop turns.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from app.outbox import heartbeat

_SCRIPT = Path(heartbeat.__file__)


def test_a_fresh_heartbeat_is_alive(tmp_path: Path) -> None:
    path = tmp_path / "hb"
    assert not heartbeat.is_fresh(path, max_age=600)

    heartbeat.beat(path)

    assert heartbeat.is_fresh(path, max_age=600)


def test_an_old_heartbeat_is_dead(tmp_path: Path) -> None:
    path = tmp_path / "hb"
    heartbeat.beat(path)
    old = time.time() - 1000
    os.utime(path, (old, old))

    assert not heartbeat.is_fresh(path, max_age=600)
    # A new beat makes it alive again.
    heartbeat.beat(path)
    assert heartbeat.is_fresh(path, max_age=600)


def test_the_window_follows_the_check_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HEALTH_CHECK_INTERVAL", raising=False)
    assert heartbeat.max_age_seconds() == 300 + heartbeat.CHECK_GRACE_SECONDS
    monkeypatch.setenv("HEALTH_CHECK_INTERVAL", "900")
    assert heartbeat.max_age_seconds() == 900 + heartbeat.CHECK_GRACE_SECONDS
    monkeypatch.setenv("HEALTH_CHECK_INTERVAL", "not-a-number")
    assert heartbeat.max_age_seconds() == 300 + heartbeat.CHECK_GRACE_SECONDS


def _run_script(path: Path, interval: str = "300") -> subprocess.CompletedProcess[str]:
    """Run the healthcheck as Docker does (``python -I app/outbox/heartbeat.py``)."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HEALTH_HEARTBEAT_FILE": str(path),
        "HEALTH_CHECK_INTERVAL": interval,
    }
    return subprocess.run(  # noqa: S603 — our own script
        [
            sys.executable,
            "-I",
            "-c",
            # Run the file as a script, then prove the app was not imported.
            "import runpy, sys\n"
            "try:\n"
            f"    runpy.run_path({str(_SCRIPT)!r}, run_name='__main__')\n"
            "except SystemExit as exc:\n"
            "    assert not any(m == 'app' or m.startswith('app.') "
            "for m in sys.modules), 'the healthcheck imported the app'\n"
            "    raise\n",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_the_docker_healthcheck_script(tmp_path: Path) -> None:
    path = tmp_path / "hb"
    assert _run_script(path).returncode == 1  # never beaten

    heartbeat.beat(path)
    done = _run_script(path)
    assert done.returncode == 0, done.stderr

    old = time.time() - 700
    os.utime(path, (old, old))
    assert _run_script(path, interval="300").returncode == 1
    # A longer interval widens the window.
    assert _run_script(path, interval="600").returncode == 0


def test_the_script_runs_standalone(tmp_path: Path) -> None:
    """Exactly the compose command: no ``app`` package on the path."""
    path = tmp_path / "hb"
    heartbeat.beat(path)
    result = subprocess.run(  # noqa: S603 — our own script
        [sys.executable, "-I", str(_SCRIPT)],
        env={"PATH": os.environ.get("PATH", ""), "HEALTH_HEARTBEAT_FILE": str(path)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.asyncio
async def test_the_scheduler_beats_even_when_the_outbox_check_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.outbox import health_scheduler

    path = tmp_path / "hb"
    monkeypatch.setenv("HEALTH_HEARTBEAT_FILE", str(path))

    async def _error() -> dict[str, Any]:
        # Age the start-up beat: only a beat written after this check can make
        # the file fresh again, so the per-cycle beat is what is tested.
        old = time.time() - 1000
        os.utime(path, (old, old))
        return {"status": "error", "timestamp": "", "error": "redis down"}

    async def _no_alert(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(
        "app.outbox.health_scheduler.health_checker.check_orphaned_jobs", _error
    )
    monkeypatch.setattr("app.outbox.health_scheduler.alert", _no_alert)

    scheduler = health_scheduler.HealthCheckScheduler()
    scheduler.running = True

    sleeps: list[tuple[float, bool]] = []

    async def _stop_after_one_cycle(seconds: float) -> None:
        # Recorded, not asserted here: the loop's ``except Exception`` would
        # swallow an AssertionError (and beat on its error path).
        sleeps.append((seconds, heartbeat.is_fresh(path, max_age=60)))
        scheduler.running = False

    monkeypatch.setattr(
        "app.outbox.health_scheduler.asyncio.sleep", _stop_after_one_cycle
    )

    await scheduler._run_scheduler()

    # One normal cycle, ended by the regular wait (not the error path), and
    # the heartbeat was written by that cycle: the start-up one was aged by
    # the check.
    assert sleeps == [(health_scheduler.HEALTH_CHECK_INTERVAL, True)]
