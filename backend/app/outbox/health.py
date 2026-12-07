"""
Health check system for outbox and ARQ jobs consistency.

This module provides functionality to detect and recover from:
- ARQ jobs left in Redis whose outbox event no longer exists
- Outbox events stuck RUNNING with no ARQ job behind them
- Redis/ARQ connectivity issues
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from arq.connections import ArqRedis
from arq.constants import job_key_prefix
from sqlalchemy import update
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.arq_pool import get_arq_pool
from app.core.db import engine
from app.outbox.models import OutboxEvent
from app.outbox.poller import MAX_ATTEMPTS, STALE_RUNNING_MINUTES

logger = logging.getLogger(__name__)

#: Job ids the poller gives outbox jobs: ``outbox:<event uuid>:<handler>``
#: (``app.outbox.poller``); arq stores a queued job under ``arq:job:<job id>``
#: as a plain (serialized) string value.
OUTBOX_JOB_ID_PREFIX = "outbox:"


def _event_id_of(job_id: str) -> str | None:
    """The event UUID inside an outbox job id, ``None`` if it has none."""
    parts = job_id.split(":")
    if len(parts) < 3 or parts[0] != "outbox":
        return None
    try:
        return str(UUID(parts[1]))
    except ValueError:
        return None


async def _close_pool(pool: ArqRedis) -> None:
    """Close the pool a check opened (the scheduler runs for months)."""
    try:
        await pool.aclose()
    except Exception as exc:  # noqa: BLE001 — closing must never fail a check
        logger.debug("Closing the ARQ pool failed: %s", exc)


class OutboxHealthChecker:
    """
    Health checker for outbox/ARQ consistency.

    Detects and recovers from:
    - ARQ jobs in Redis whose outbox event does not exist (orphaned jobs)
    - Events stuck RUNNING past the poller's stale window without any ARQ job
      (missing jobs), put back to PENDING
    """

    def __init__(self, stale_threshold_minutes: int = 10) -> None:
        """
        Initialize health checker.

        Args:
            stale_threshold_minutes: window of the "recent events" statistic
        """
        self.stale_threshold = timedelta(minutes=stale_threshold_minutes)

    @staticmethod
    def _running_cutoff() -> datetime:
        """A RUNNING event updated after this may be being enqueued right
        now by the poller (RUNNING lives seconds): never touch it."""
        return datetime.now(UTC) - timedelta(minutes=STALE_RUNNING_MINUTES)

    async def _outbox_jobs(self, pool: ArqRedis) -> list[dict[str, Any]]:
        """The outbox jobs queued (or running) in Redis, found by key name."""
        jobs: list[dict[str, Any]] = []
        async for raw_key in pool.scan_iter(
            match=f"{job_key_prefix}{OUTBOX_JOB_ID_PREFIX}*"
        ):
            key = raw_key.decode() if isinstance(raw_key, bytes) else str(raw_key)
            job_id = key[len(job_key_prefix) :]
            jobs.append(
                {"key": key, "job_id": job_id, "event_id": _event_id_of(job_id)}
            )
        return jobs

    async def check_orphaned_jobs(self) -> dict[str, Any]:
        """
        Check for ARQ jobs without corresponding outbox events or vice versa.

        Returns:
            Dict with health check results and stats
        """
        pool: ArqRedis | None = None
        try:
            pool = await get_arq_pool()  # type: ignore[no-untyped-call]
            outbox_jobs = await self._outbox_jobs(pool)
            redis_event_ids = {
                job["event_id"] for job in outbox_jobs if job["event_id"] is not None
            }

            async with AsyncSession(engine) as session:
                recent_result = await session.exec(
                    select(OutboxEvent)
                    .where(col(OutboxEvent.status).in_(["RUNNING", "DONE"]))
                    .where(
                        col(OutboxEvent.updated_at)
                        > datetime.now(UTC) - self.stale_threshold
                    )
                )
                recent_events = recent_result.all()

                # Events the queued jobs belong to, whatever their age: a job
                # retried with a backoff outlives the "recent" window.
                known_ids: set[str] = set()
                if redis_event_ids:
                    known_result = await session.exec(
                        select(OutboxEvent.id).where(
                            col(OutboxEvent.id).in_(
                                [UUID(event_id) for event_id in redis_event_ids]
                            )
                        )
                    )
                    known_ids = {str(event_id) for event_id in known_result.all()}

                stuck_result = await session.exec(
                    select(OutboxEvent)
                    .where(col(OutboxEvent.status) == "RUNNING")
                    .where(col(OutboxEvent.updated_at) < self._running_cutoff())
                )
                stuck_events = stuck_result.all()

            orphaned_jobs = [
                {"key": job["key"], "job_id": job["job_id"]}
                for job in outbox_jobs
                if job["event_id"] is None or job["event_id"] not in known_ids
            ]
            missing_jobs = [
                {
                    "event_id": str(event.id),
                    "type": event.type,
                    "status": event.status,
                    "updated_at": event.updated_at.isoformat(),
                }
                for event in stuck_events
                if str(event.id) not in redis_event_ids
            ]

            return {
                "status": "healthy"
                if not orphaned_jobs and not missing_jobs
                else "degraded",
                "timestamp": datetime.now(UTC).isoformat(),
                "stats": {
                    "redis_jobs": len(outbox_jobs),
                    "recent_events": len(recent_events),
                    "orphaned_jobs": len(orphaned_jobs),
                    "missing_jobs": len(missing_jobs),
                },
                "issues": {
                    "orphaned_jobs": orphaned_jobs,
                    "missing_jobs": missing_jobs,
                },
            }

        except Exception as e:
            logger.error("Health check failed: %s", str(e))
            return {
                "status": "error",
                "timestamp": datetime.now(UTC).isoformat(),
                "error": str(e),
            }
        finally:
            if pool is not None:
                await _close_pool(pool)

    async def recover_missing_jobs(self) -> dict[str, Any]:
        """
        Recover from missing ARQ jobs by resetting outbox events to PENDING.

        This allows the poller to re-enqueue them. Same rules as the poller's
        own ``_release_stale_running``: only events RUNNING for longer than
        ``STALE_RUNNING_MINUTES`` (re-checked in the UPDATE itself, so an
        event the poller picked up meanwhile is left alone), the put-back
        counts as an attempt, and past ``MAX_ATTEMPTS`` the event is FAILED.
        """
        recovered: list[dict[str, Any]] = []

        try:
            health_status = await self.check_orphaned_jobs()
            missing_jobs = health_status.get("issues", {}).get("missing_jobs", [])

            if not missing_jobs:
                return {"recovered": 0, "events": []}

            ids = [UUID(missing["event_id"]) for missing in missing_jobs]
            async with AsyncSession(engine) as session:
                result = await session.execute(
                    update(OutboxEvent)
                    .where(
                        col(OutboxEvent.id).in_(ids),
                        col(OutboxEvent.status) == "RUNNING",
                        col(OutboxEvent.updated_at) < self._running_cutoff(),
                    )
                    .values(
                        status="PENDING",
                        attempts=OutboxEvent.attempts + 1,
                        next_run_at=datetime.now(UTC),
                        last_error="Recovered from missing ARQ job",
                    )
                    .returning(
                        col(OutboxEvent.id),
                        col(OutboxEvent.type),
                        col(OutboxEvent.attempts),
                    )
                )
                rows = result.all()
                abandoned = [row[0] for row in rows if row[2] >= MAX_ATTEMPTS]
                if abandoned:
                    await session.execute(
                        update(OutboxEvent)
                        .where(
                            col(OutboxEvent.id).in_(abandoned),
                            col(OutboxEvent.status) == "PENDING",
                        )
                        .values(
                            status="FAILED",
                            last_error=(
                                "abandoned: its processing never completes "
                                "(missing ARQ job)"
                            ),
                        )
                    )
                await session.commit()

            recovered = [
                {"event_id": str(row[0]), "type": row[1], "attempt": row[2]}
                for row in rows
            ]
            logger.debug("Recovered %d missing jobs", len(recovered))
            return {"recovered": len(recovered), "events": recovered}

        except Exception as e:
            logger.error("Recovery failed: %s", str(e))
            return {"recovered": 0, "error": str(e)}


# Global instance
health_checker = OutboxHealthChecker()


async def run_health_check() -> dict[str, Any]:
    """
    Run a complete health check and recovery.

    Usage:
        python -c "import asyncio; from app.outbox.health import run_health_check; asyncio.run(run_health_check())"
    """
    logger.debug("Starting outbox health check...")

    # Check for issues
    health_status = await health_checker.check_orphaned_jobs()

    stats = health_status.get("stats", {})
    logger.info("Outbox health: %s", health_status["status"], extra=dict(stats))

    # Recover if needed
    if stats.get("missing_jobs", 0) > 0:
        recovery_result = await health_checker.recover_missing_jobs()
        logger.info("Recovered %s outbox events", recovery_result["recovered"])

    return health_status


if __name__ == "__main__":
    asyncio.run(run_health_check())
