"""The outbox health check against a REAL Redis and database.

In production the check always answered "error" (``ArqRedis`` has no
``_redis``; and arq stores a job as a string, not a hash), so the container's
healthcheck failed for ever and the autoheal restarted it every few minutes.
With the crash fixed, its recovery of "missing jobs" must not race the
poller: an event RUNNING for seconds is being enqueued right now.
"""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.arq_pool import arq_redis_settings
from app.outbox import health
from app.outbox.models import OutboxEvent, OutboxStatus
from app.outbox.poller import MAX_ATTEMPTS, STALE_RUNNING_MINUTES

#: A Redis database of its own, emptied around each test.
_TEST_REDIS_DB = 15
_STRICT = os.environ.get("STRICT_INTEGRATION_DB", "0").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}


def _test_redis_settings() -> RedisSettings:
    settings = arq_redis_settings()
    settings.database = _TEST_REDIS_DB
    settings.conn_retries = 0
    return settings


@pytest_asyncio.fixture
async def redis_pools(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[list[ArqRedis], None]:
    """Point the checker at a real Redis (database 15) and at the test DB;
    yields the pools it opened, to check it closes them."""
    try:
        admin = await create_pool(_test_redis_settings())
        await admin.ping()
    except Exception as exc:  # noqa: BLE001 — no Redis on this machine
        if _STRICT:
            pytest.fail(f"integration Redis unavailable: {exc}")
        pytest.skip(f"integration Redis unavailable: {exc}")
    await admin.flushdb()

    opened: list[ArqRedis] = []

    async def _pool() -> ArqRedis:
        pool = await create_pool(_test_redis_settings())
        closed = pool.aclose

        async def _aclose(*args: Any, **kwargs: Any) -> None:
            pool.closed_by_check = True  # type: ignore[attr-defined]
            await closed(*args, **kwargs)

        pool.aclose = _aclose  # type: ignore[method-assign]
        opened.append(pool)
        return pool

    monkeypatch.setattr(health, "get_arq_pool", _pool)
    monkeypatch.setattr(health, "engine", db_session.bind)
    try:
        yield opened
    finally:
        await admin.flushdb()
        await admin.aclose()


async def _enqueue(event_id: object) -> None:
    """Queue an outbox job exactly as the poller does."""
    pool = await create_pool(_test_redis_settings())
    try:
        job = await pool.enqueue_job(
            "execute_outbox_handler",
            handler_path="app.handlers:send_invoice",
            event_id=str(event_id),
            event_type="payment.captured",
            payload={},
            _job_id=f"outbox:{event_id}:send_invoice",
        )
        assert job is not None
    finally:
        await pool.aclose()


def _event(
    status: OutboxStatus, *, minutes_ago: float, attempts: int = 0
) -> OutboxEvent:
    event = OutboxEvent(
        type="payment.captured", payload={}, status=status, attempts=attempts
    )
    event.updated_at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    return event


def _all_closed(pools: list[ArqRedis]) -> bool:
    return bool(pools) and all(getattr(p, "closed_by_check", False) for p in pools)


@pytest.mark.asyncio
async def test_an_empty_redis_is_healthy(redis_pools: list[ArqRedis]) -> None:
    result = await health.health_checker.check_orphaned_jobs()

    assert result["status"] == "healthy", result
    assert result["stats"]["redis_jobs"] == 0
    # The scheduler calls it every 5 minutes for months: no leaked pool.
    assert _all_closed(redis_pools)


@pytest.mark.asyncio
async def test_a_queued_job_of_a_recent_done_event_is_fine(
    db_session: AsyncSession, redis_pools: list[ArqRedis]
) -> None:
    event = _event("DONE", minutes_ago=0)
    db_session.add(event)
    event_id = event.id
    await db_session.commit()
    await _enqueue(event_id)

    result = await health.health_checker.check_orphaned_jobs()

    assert result["status"] == "healthy", result
    assert result["stats"]["redis_jobs"] == 1
    assert result["stats"]["recent_events"] == 1
    assert _all_closed(redis_pools)


@pytest.mark.asyncio
@pytest.mark.usefixtures("redis_pools")
async def test_a_job_retried_long_after_its_event_is_not_orphaned(
    db_session: AsyncSession,
) -> None:
    """A job deferred by arq's backoff outlives the "recent" window: its
    event still exists, nothing to report."""
    event = _event("DONE", minutes_ago=60)
    db_session.add(event)
    event_id = event.id
    await db_session.commit()
    await _enqueue(event_id)

    result = await health.health_checker.check_orphaned_jobs()

    assert result["status"] == "healthy", result


@pytest.mark.asyncio
@pytest.mark.usefixtures("redis_pools")
async def test_a_job_without_its_event_is_orphaned() -> None:
    await _enqueue("6f1d3c1e-9a43-4a39-9d1c-6ad3f0f9b0a1")

    result = await health.health_checker.check_orphaned_jobs()

    assert result["status"] == "degraded", result
    assert result["stats"]["orphaned_jobs"] == 1


@pytest.mark.asyncio
async def test_a_stuck_running_event_is_recovered_one_being_enqueued_is_not(
    db_session: AsyncSession, redis_pools: list[ArqRedis]
) -> None:
    stuck = _event("RUNNING", minutes_ago=STALE_RUNNING_MINUTES + 10)
    # The poller marked it RUNNING a second ago and is enqueuing it now.
    enqueuing = _event("RUNNING", minutes_ago=0)
    # Stuck too, but its job is in Redis: not missing.
    queued = _event("RUNNING", minutes_ago=STALE_RUNNING_MINUTES + 10)
    db_session.add_all([stuck, enqueuing, queued])
    stuck_id, enqueuing_id, queued_id = stuck.id, enqueuing.id, queued.id
    await db_session.commit()
    await _enqueue(queued_id)

    result = await health.health_checker.check_orphaned_jobs()
    assert result["status"] == "degraded", result
    assert [m["event_id"] for m in result["issues"]["missing_jobs"]] == [str(stuck_id)]

    recovery = await health.health_checker.recover_missing_jobs()
    assert recovery["recovered"] == 1, recovery

    db_session.expire_all()
    reloaded = await db_session.get(OutboxEvent, stuck_id)
    untouched = await db_session.get(OutboxEvent, enqueuing_id)
    kept = await db_session.get(OutboxEvent, queued_id)
    assert reloaded is not None
    # Same rule as the poller's own release: the put-back is an attempt.
    assert (reloaded.status, reloaded.attempts) == ("PENDING", 1)
    assert untouched is not None
    assert (untouched.status, untouched.attempts) == ("RUNNING", 0)
    assert kept is not None and kept.status == "RUNNING"
    assert _all_closed(redis_pools)


@pytest.mark.asyncio
@pytest.mark.usefixtures("redis_pools")
async def test_an_event_recovered_too_often_is_abandoned(
    db_session: AsyncSession,
) -> None:
    deadly = _event(
        "RUNNING", minutes_ago=STALE_RUNNING_MINUTES + 10, attempts=MAX_ATTEMPTS - 1
    )
    db_session.add(deadly)
    deadly_id = deadly.id
    await db_session.commit()

    recovery = await health.health_checker.recover_missing_jobs()
    assert recovery["recovered"] == 1, recovery

    db_session.expire_all()
    reloaded = await db_session.get(OutboxEvent, deadly_id)
    assert reloaded is not None
    assert (reloaded.status, reloaded.attempts) == ("FAILED", MAX_ATTEMPTS)


@pytest.mark.asyncio
async def test_run_health_check_survives_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``run_health_check`` read ``stats`` that an "error" result lacks."""

    async def _down() -> ArqRedis:
        raise ConnectionError("redis down")

    monkeypatch.setattr(health, "get_arq_pool", _down)

    result = await health.run_health_check()

    assert result["status"] == "error"
