"""The monthly budget: reserved before each call, under a lock.

``reserve`` takes a Postgres advisory lock (transaction scope), then checks
``spent this month + reserved by the open generations + estimate ≤ budget``.
The caller writes its generation (``estimated_usd``) in the same transaction
and commits: the lock is released with the reservation visible, so two
concurrent requests can never both pass the last dollars. One-by-one calls
and batches share the budget. Months are calendar months in UTC, like the
Anthropic invoice.

Alerts (``ai.budget_threshold`` at ``ai_budget_alert_pct`` %,
``ai.budget_reached`` at 100 %) go out once per month and threshold: a row of
``ai_budget_alerts`` is the marker.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.errors import AppError
from app.core.operator_messages import alert
from app.features.ai_writing.models import (
    OPEN_GENERATION_STATUSES,
    AiBatch,
    AiBudgetAlert,
    AiGeneration,
    BatchStatus,
)

logger = logging.getLogger(__name__)

#: Key of the advisory lock (any constant shared by every process).
LOCK_KEY = 0x41495752  # "AIWR"


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_label(now: datetime | None = None) -> str:
    return month_start(now).strftime("%Y-%m")


@dataclass(frozen=True)
class BudgetState:
    spent: Decimal
    reserved: Decimal
    budget: Decimal

    @property
    def committed(self) -> Decimal:
        return self.spent + self.reserved


async def monthly_budget(session: AsyncSession) -> Decimal:
    value = await runtime_settings.get("ai_monthly_budget_usd", session)
    return Decimal(str(value if value is not None else 0))


async def state(session: AsyncSession, now: datetime | None = None) -> BudgetState:
    since = month_start(now)
    spent = (
        await session.exec(
            select(func.coalesce(func.sum(AiGeneration.cost_usd), 0)).where(
                col(AiGeneration.created_at) >= since,
                col(AiGeneration.cost_usd).is_not(None),
            )
        )
    ).one()
    reserved = (
        await session.exec(
            select(func.coalesce(func.sum(AiGeneration.estimated_usd), 0)).where(
                col(AiGeneration.status).in_(OPEN_GENERATION_STATUSES),
            )
        )
    ).one()
    # A batch being built holds its estimate until its items (generations)
    # take it over at submission.
    building = (
        await session.exec(
            select(func.coalesce(func.sum(AiBatch.reserved_usd), 0)).where(
                col(AiBatch.status) == BatchStatus.BUILDING.value,
            )
        )
    ).one()
    return BudgetState(
        spent=Decimal(str(spent)),
        reserved=Decimal(str(reserved)) + Decimal(str(building)),
        budget=await monthly_budget(session),
    )


async def lock(session: AsyncSession) -> None:
    """The budget lock, held until the transaction ends."""
    await session.exec(text("SELECT pg_advisory_xact_lock(:k)").bindparams(k=LOCK_KEY))  # type: ignore[call-overload]


async def reserve(
    session: AsyncSession, estimate: Decimal, *, replacing: Decimal = Decimal(0)
) -> BudgetState:
    """Lock and check that ``estimate`` fits; raise 409 ``ai.budget_exceeded``.

    ``replacing`` is a reservation the caller already holds and gives up in
    the same transaction (a batch being built, whose items take it over).
    The caller must write its reservation in the same transaction, then
    commit (which releases the lock).
    """
    await lock(session)
    current = await state(session)
    if current.committed - replacing + estimate > current.budget:
        await session.rollback()
        await check_alerts(session)
        raise AppError(
            code="ai.budget_exceeded",
            status_code=409,
            message=(
                "Monthly AI budget reached: no new request until next month "
                "or a higher budget."
            ),
            details={
                "spent": f"{current.committed - replacing:.2f}",
                "budget": f"{current.budget:.2f}",
            },
        )
    return current


async def _mark(session: AsyncSession, month: str, kind: str) -> bool:
    """Record that ``kind`` was sent for ``month``; False when it already was."""
    result = await session.exec(
        pg_insert(AiBudgetAlert)
        .values(month=month, kind=kind, sent_at=datetime.now(UTC))
        .on_conflict_do_nothing()
        .returning(col(AiBudgetAlert.month))
    )
    inserted = result.first() is not None
    await session.commit()
    return inserted


async def check_alerts(session: AsyncSession) -> list[str]:
    """Send the monthly alerts the spending has just crossed (never raises)."""
    sent: list[str] = []
    try:
        current = await state(session)
        if current.budget <= 0:
            return sent
        pct = await runtime_settings.get("ai_budget_alert_pct", session)
        threshold = current.budget * Decimal(str(pct or 80)) / Decimal(100)
        month = month_label()
        values = {
            "spent": f"{current.spent:.2f}",
            "budget": f"{current.budget:.2f}",
            "pct": str(pct),
        }
        if current.spent >= current.budget and await _mark(session, month, "reached"):
            await alert("ai.budget_reached", source="ai_writing", **values)
            sent.append("reached")
        elif current.spent >= threshold and await _mark(session, month, "threshold"):
            await alert("ai.budget_threshold", source="ai_writing", **values)
            sent.append("threshold")
    except Exception:  # noqa: BLE001 - an alert must never break a generation
        logger.exception("AI budget alert check failed")
    return sent


__all__ = [
    "LOCK_KEY",
    "BudgetState",
    "check_alerts",
    "lock",
    "month_label",
    "month_start",
    "reserve",
    "state",
]
