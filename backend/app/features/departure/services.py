"""Grouped departure workflows: assisted close, recurrence, reminders.

Everything here works on an open session and never commits, except where
documented; the endpoints and the cron task own the transactions.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.core.webhook import WebhookOutcome, post_json
from app.features.departure.crud import (
    DEAD_ORDER_STATUSES,
    crud_grouped_departure,
    utcnow,
)
from app.features.departure.models import (
    DEFAULT_REMINDERS,
    DEPARTURE_TRANSITIONS,
    DepartureReminder,
    DepartureReminderWrite,
    GroupedDeparture,
)
from app.features.integrations.services.checkout_availability import (
    refresh_supplier_availability,
)
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.order.models.order_status import OrderStatus
from app.features.order.services.fulfillment import supplier_quantity
from app.features.order.services.status import (
    SUPPLIER_PURCHASE_STATUSES,
    propagate_departure_status,
)
from app.features.product.models.product import Product

logger = logging.getLogger(__name__)

SOCIAL_WEBHOOK_SETTING_KEY = "social_webhook_url"
#: The shop's clock: cut-off days, reminder hour (``SHOP_TIMEZONE``).
LOCAL_TZ = ZoneInfo(settings.SHOP_TIMEZONE or "Pacific/Tahiti")
REMINDER_HOUR = time(9, 0)


# --- Steps ------------------------------------------------------------------


def check_departure_transition(departure: GroupedDeparture, new: str) -> None:
    """Refuse a step the departure cannot take from where it stands
    (``DEPARTURE_TRANSITIONS``). Whatever the way in (next step, edit form,
    purchase order), a departure taking orders is first closed."""
    old = departure.status
    if new == old or new in DEPARTURE_TRANSITIONS.get(old, ()):
        return
    details = {"departure_id": str(departure.id), "status": old, "requested": new}
    if old in ("draft", "open"):
        raise AppError(
            code="grouped_departure.close_required",
            status_code=409,
            message=(
                "Close this departure with “Close the departure”: thresholds, supplier stock and the next departure are handled there."
            ),
            details=details,
        )
    raise AppError(
        code="grouped_departure.step_not_allowed",
        status_code=409,
        message="A departure moves one step at a time, forward or back.",
        details=details,
    )


async def move_departure(
    session: AsyncSession,
    *,
    departure: GroupedDeparture,
    status: str,
    changed_by_id: uuid.UUID | None,
) -> int:
    """Move the departure to ``status`` and its orders with it; returns the
    number of orders moved. Does not commit."""
    check_departure_transition(departure, status)
    if departure.status == status:
        return 0
    departure.status = status
    session.add(departure)
    return await propagate_departure_status(
        session,
        departure_id=departure.id,
        departure_status=status,
        changed_by_id=changed_by_id,
    )


# --- Assisted close ---------------------------------------------------------


class Shortage(BaseModel):
    """A product the supplier can no longer serve in full at close time."""

    product_id: uuid.UUID
    product_name: str
    supplier_name: str | None
    supplier_sku: str | None
    ordered_quantity: int
    available_quantity: int
    order_ids: list[uuid.UUID]
    order_numbers: list[str | None]


class CloseResult(BaseModel):
    """What the admin has to arbitrate after a close."""

    departure_id: uuid.UUID
    closed: bool
    orders_count: int
    orders_total: Decimal
    threshold_reached: bool
    shortages: list[Shortage]
    unpaid_order_ids: list[uuid.UUID]
    next_departure_id: uuid.UUID | None = None


async def _attached_orders(
    session: AsyncSession, departure_id: uuid.UUID
) -> list[tuple[Order, str | None]]:
    rows = (
        await session.exec(
            select(Order, OrderStatus.name)
            .join(OrderStatus, col(OrderStatus.id) == col(Order.order_status_id))
            .where(
                col(Order.grouped_departure_id) == departure_id,
                col(Order.is_active).is_(True),
                # A cancelled or refunded order is no « unpaid order » of the
                # departure: it is out of it.
                col(OrderStatus.name).not_in(DEAD_ORDER_STATUSES),
            )
        )
    ).all()
    return [(order, name) for order, name in rows]


async def find_shortages(session: AsyncSession, orders: list[Order]) -> list[Shortage]:
    """Refresh the supplier stock of every product ordered and report the
    products whose live quantity does not cover the total ordered.

    Only products the supplier actually answered for are compared (a product
    reserved from a lot or a local stock has no live quantity to check), and
    only the units the supplier has to provide: those served from the shop's
    own stock at checkout are not asked of it.
    """
    if not orders:
        return []
    order_ids = [o.id for o in orders]
    # A service article is bought from nobody: no stock to check.
    lines = (
        await session.exec(
            select(OrderLine)
            .join(Product, col(Product.id) == col(OrderLine.product_id))
            .where(
                col(OrderLine.order_id).in_(order_ids),
                col(OrderLine.is_active).is_(True),
                col(Product.is_service).is_(False),
            )
        )
    ).all()
    ordered: dict[uuid.UUID, int] = {}
    by_product_orders: dict[uuid.UUID, set[uuid.UUID]] = {}
    for line in lines:
        quantity = supplier_quantity(line)
        if quantity <= 0:
            continue
        ordered[line.product_id] = ordered.get(line.product_id, 0) + quantity
        by_product_orders.setdefault(line.product_id, set()).add(line.order_id)
    if not ordered:
        return []
    products = list(
        (
            await session.exec(
                select(Product).where(col(Product.id).in_(list(ordered)))
            )
        ).all()
    )
    live = await refresh_supplier_availability(session, products)
    numbers = {o.id: o.order_number for o in orders}
    shortages: list[Shortage] = []
    for product in products:
        sku = str(product.supplier_sku or "")
        if sku not in live:
            continue
        available = int(live[sku])
        needed = ordered[product.id]
        if available >= needed:
            continue
        ids = sorted(by_product_orders[product.id], key=str)
        shortages.append(
            Shortage(
                product_id=product.id,
                product_name=product.name,
                supplier_name=product.supplier_name,
                supplier_sku=product.supplier_sku,
                ordered_quantity=needed,
                available_quantity=available,
                order_ids=ids,
                order_numbers=[numbers.get(i) for i in ids],
            )
        )
    return shortages


def threshold_reached(
    departure: GroupedDeparture, *, total: Decimal, units: int
) -> bool:
    """Optional minimums: both must be met when set."""
    if departure.min_amount is not None and total < departure.min_amount:
        return False
    return not (departure.min_units is not None and units < departure.min_units)


async def close_departure(
    session: AsyncSession,
    *,
    departure: GroupedDeparture,
    force: bool = False,
    check_stock: bool = True,
) -> CloseResult:
    """Close a departure: live stock check, thresholds, recurrence. The
    departure stays published so its customers can still follow it.

    Without ``force`` the departure stays open when a threshold is not met
    (the admin sees the numbers and decides). ``check_stock=False`` asks the
    supplier only when the departure does close: the cron passes every 15
    minutes over a departure left open below its threshold, and called the
    supplier API for every product each time to report nothing. Does not
    commit.
    """
    attached = await _attached_orders(session, departure.id)
    # The orders of the purchase order: what the thresholds and the live stock
    # are compared with is what is bought.
    followers = [o for o, name in attached if name in SUPPLIER_PURCHASE_STATUSES]
    unpaid = [o.id for o, name in attached if name not in SUPPLIER_PURCHASE_STATUSES]
    total = sum((o.total_amount for o in followers), Decimal(0))
    units = 0
    if followers:
        units = int(
            sum(
                # The units that travel: a service article ships nothing, and
                # units served from local stock are already here.
                supplier_quantity(line)
                for line in (
                    await session.exec(
                        select(OrderLine)
                        .join(Product, col(Product.id) == col(OrderLine.product_id))
                        .where(
                            col(OrderLine.order_id).in_([o.id for o in followers]),
                            col(OrderLine.is_active).is_(True),
                            col(Product.is_service).is_(False),
                        )
                    )
                ).all()
            )
        )
    reached = threshold_reached(departure, total=total, units=units)
    closed = reached or force
    shortages = (
        await find_shortages(session, followers) if closed or check_stock else []
    )

    next_id: uuid.UUID | None = None
    if closed and departure.status in ("draft", "open"):
        # Stays published: the banner and the checkout only pick an open
        # departure, and the customers who ordered keep following this one
        # (public GET /grouped-departures/{id}) until it is distributed.
        departure.status = "closed"
        session.add(departure)
        if departure.recurrence_days:
            # Opened in advance while this one waited below its threshold:
            # not a second one.
            next_id = (await ensure_next_departure(session, departure)).id

    return CloseResult(
        departure_id=departure.id,
        closed=closed,
        orders_count=len(followers),
        orders_total=total,
        threshold_reached=reached,
        shortages=shortages,
        unpaid_order_ids=unpaid,
        next_departure_id=next_id,
    )


async def close_due_departures(
    session: AsyncSession, *, now: datetime | None = None
) -> dict[str, list[str]]:
    """The open departures whose cut-off has passed (functional audit,
    November 2026: nothing closed them but the admin, and until then no
    departure was open — the new orders were attached to none, and the next
    departure of a recurring one did not exist).

    Each is closed like the admin would, without forcing: a departure whose
    threshold is reached closes (the next one opens), the others stay open
    for the admin to decide — they are returned, to be told. Commits.
    """
    current = now or utcnow()
    due = (
        await session.exec(
            select(GroupedDeparture).where(
                col(GroupedDeparture.is_active).is_(True),
                col(GroupedDeparture.status) == "open",
                col(GroupedDeparture.order_cutoff_at) <= current,
            )
        )
    ).all()
    closed: list[str] = []
    waiting: list[str] = []
    for departure in due:
        name = departure.name
        result = await close_departure(
            session, departure=departure, force=False, check_stock=False
        )
        (closed if result.closed else waiting).append(name)
        if not result.closed and departure.recurrence_days:
            # Left open below its threshold for the admin to decide: the new
            # orders go to the following departure meanwhile — they were
            # attached to none (decision of 18/11/2026, option B).
            await ensure_next_departure(session, departure)
        if result.closed and (result.shortages or result.unpaid_order_ids):
            # The admin route returns these « to arbitrate »; nobody reads
            # the answer of a cron.
            logger.warning(
                "Departure « %s » closed with %d shortage(s) and %d unpaid order(s)",
                name,
                len(result.shortages),
                len(result.unpaid_order_ids),
            )
    await session.commit()
    return {"closed": closed, "below_threshold": waiting}


_NEXT_SUFFIX = " (suivant)"


async def ensure_next_departure(
    session: AsyncSession, departure: GroupedDeparture
) -> GroupedDeparture:
    """The following departure of a recurring one, created once."""
    if departure.next_departure_id is not None:
        existing = await session.get(GroupedDeparture, departure.next_departure_id)
        if existing is not None and existing.is_active:
            return existing
    nxt = await spawn_next_departure(session, departure)
    departure.next_departure_id = nxt.id
    session.add(departure)
    await session.flush()
    return nxt


async def spawn_next_departure(
    session: AsyncSession, departure: GroupedDeparture
) -> GroupedDeparture:
    """The following departure of a recurring one: same settings, dates
    shifted by ``recurrence_days``, reminders copied, open and published."""
    period = timedelta(days=int(departure.recurrence_days or 0))
    shift = period
    # The next cut-off is in the future: a departure closed several periods
    # late (the automatic close catching up) opened a successor already past
    # its date, whose overdue reminders were posted, then closed in turn.
    now = utcnow()
    cutoff = departure.order_cutoff_at
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=UTC)
    while period > timedelta(0) and cutoff + shift <= now:
        shift += period
    # One suffix, not one per generation (the name is 200 characters).
    base_name = departure.name.removesuffix(_NEXT_SUFFIX)
    nxt = GroupedDeparture(
        name=f"{base_name}{_NEXT_SUFFIX}"[:200],
        order_cutoff_at=departure.order_cutoff_at + shift,
        estimated_delivery_at=(
            departure.estimated_delivery_at + shift
            if departure.estimated_delivery_at
            else None
        ),
        departure_at=departure.departure_at + shift if departure.departure_at else None,
        status="open",
        is_published=True,
        min_amount=departure.min_amount,
        min_units=departure.min_units,
        recurrence_days=departure.recurrence_days,
        service_level=departure.service_level,
        notes=departure.notes,
    )
    session.add(nxt)
    await session.flush()
    reminders = (
        await session.exec(
            select(DepartureReminder).where(
                col(DepartureReminder.grouped_departure_id) == departure.id,
                col(DepartureReminder.is_active).is_(True),
            )
        )
    ).all()
    for reminder in reminders:
        await add_reminder(
            session,
            nxt,
            DepartureReminderWrite(
                offset_days=reminder.offset_days,
                anchor=reminder.anchor,
                channel=reminder.channel,
                message_template=reminder.message_template,
                image_url=reminder.image_url,
            ),
        )
    return nxt


# --- Reminders --------------------------------------------------------------


def reminder_fire_time(
    departure: GroupedDeparture, *, offset_days: int, anchor: str
) -> datetime:
    """``anchor − offset`` days, at 09:00 local time (Tahiti)."""
    base = departure.order_cutoff_at
    if anchor == "departure" and departure.departure_at:
        base = departure.departure_at
    local_day = base.astimezone(LOCAL_TZ).date() - timedelta(days=offset_days)
    return datetime.combine(local_day, REMINDER_HOUR, tzinfo=LOCAL_TZ).astimezone(UTC)


def render_reminder(
    reminder: DepartureReminder, departure: GroupedDeparture, *, now: datetime
) -> str:
    """Fill the template; an unknown placeholder is left as typed."""
    cutoff_local = departure.order_cutoff_at.astimezone(LOCAL_TZ)
    days_left = max(0, (cutoff_local.date() - now.astimezone(LOCAL_TZ).date()).days)
    values = {
        "name": departure.name,
        "cutoff_date": cutoff_local.strftime("%d/%m/%Y"),
        "days_left": str(days_left),
        "delivery_date": (
            departure.estimated_delivery_at.astimezone(LOCAL_TZ).strftime("%d/%m/%Y")
            if departure.estimated_delivery_at
            else "à confirmer"
        ),
        "shop_url": settings.FRONTEND_HOST,
    }
    text = reminder.message_template
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text


async def add_reminder(
    session: AsyncSession, departure: GroupedDeparture, data: DepartureReminderWrite
) -> DepartureReminder:
    """Schedule a reminder on a departure (flushes, no commit)."""
    reminder = DepartureReminder(
        grouped_departure_id=departure.id,
        scheduled_at=reminder_fire_time(
            departure, offset_days=data.offset_days, anchor=data.anchor
        ),
        **data.model_dump(),
    )
    session.add(reminder)
    await session.flush()
    return reminder


async def add_default_reminders(
    session: AsyncSession, departure: GroupedDeparture
) -> list[DepartureReminder]:
    """J-7, J-2 and last-day reminders (only those still in the future)."""
    now = utcnow()
    created: list[DepartureReminder] = []
    for offset, template in DEFAULT_REMINDERS:
        if reminder_fire_time(departure, offset_days=offset, anchor="cutoff") <= now:
            continue
        created.append(
            await add_reminder(
                session,
                departure,
                DepartureReminderWrite(offset_days=offset, message_template=template),
            )
        )
    return created


async def reschedule_reminders(
    session: AsyncSession, departure: GroupedDeparture
) -> int:
    """Recompute the fire time of the pending reminders after a date change."""
    pending = (
        await session.exec(
            select(DepartureReminder).where(
                col(DepartureReminder.grouped_departure_id) == departure.id,
                col(DepartureReminder.status) == "scheduled",
                col(DepartureReminder.is_active).is_(True),
            )
        )
    ).all()
    for reminder in pending:
        reminder.scheduled_at = reminder_fire_time(
            departure, offset_days=reminder.offset_days, anchor=reminder.anchor
        )
        session.add(reminder)
    return len(pending)


async def load_social_webhook_url(session: AsyncSession) -> str | None:
    from app.core import runtime_settings

    value = str(await runtime_settings.get(SOCIAL_WEBHOOK_SETTING_KEY, session) or "")
    return value.strip() or None


#: Codes of the API error catalogue recorded on a reminder that did not go.
REMINDER_NO_WEBHOOK_URL = "departure.reminder.no_webhook_url"
REMINDER_DEPARTURE_CLOSED = "departure.reminder.departure_closed"


async def publish_reminder(
    session: AsyncSession,
    reminder: DepartureReminder,
    departure: GroupedDeparture,
    *,
    now: datetime,
    webhook_url: str | None,
) -> bool:
    """Post one reminder and record the outcome (flushes, no commit)."""
    text = render_reminder(reminder, departure, now=now)
    payload: dict[str, Any] = {
        "text": text,
        "link": settings.FRONTEND_HOST,
        "image_url": reminder.image_url,
        "departure": {
            "id": str(departure.id),
            "name": departure.name,
            "order_cutoff_at": departure.order_cutoff_at.isoformat(),
        },
    }
    outcome = (
        await post_json(webhook_url, payload)
        if webhook_url
        else WebhookOutcome(
            False, "No webhook URL is configured.", REMINDER_NO_WEBHOOK_URL
        )
    )
    reminder.status = "sent" if outcome.delivered else "failed"
    reminder.sent_at = now if outcome.delivered else None
    reminder.error = outcome.error
    reminder.error_code = outcome.code
    session.add(reminder)
    await session.flush()
    return outcome.delivered


async def publish_due_reminders(
    session: AsyncSession, *, now: datetime | None = None
) -> dict[str, int]:
    """Post every scheduled reminder whose time has come (cron entry point).

    A departure that is no longer open and published stops its reminders
    (cancelled), so a closed or hidden departure is never advertised.
    Commits.
    """
    now = now or utcnow()
    due = (
        await session.exec(
            select(DepartureReminder, GroupedDeparture)
            .join(
                GroupedDeparture,
                col(GroupedDeparture.id) == col(DepartureReminder.grouped_departure_id),
            )
            .where(
                col(DepartureReminder.status) == "scheduled",
                col(DepartureReminder.is_active).is_(True),
                col(DepartureReminder.scheduled_at) <= now,
            )
        )
    ).all()
    webhook_url = await load_social_webhook_url(session)
    sent = failed = cancelled = 0
    for reminder, departure in due:
        if departure.status != "open" or not departure.is_published:
            reminder.status = "cancelled"
            reminder.error = "The departure is closed or no longer published."
            reminder.error_code = REMINDER_DEPARTURE_CLOSED
            session.add(reminder)
            cancelled += 1
            continue
        if await publish_reminder(
            session, reminder, departure, now=now, webhook_url=webhook_url
        ):
            sent += 1
        else:
            failed += 1
    await session.commit()
    if failed:
        logger.warning("Departure reminders: %d failed to post", failed)
    return {"sent": sent, "failed": failed, "cancelled": cancelled}


__all__ = [
    "CloseResult",
    "Shortage",
    "add_default_reminders",
    "add_reminder",
    "check_departure_transition",
    "close_departure",
    "crud_grouped_departure",
    "find_shortages",
    "move_departure",
    "publish_due_reminders",
    "publish_reminder",
    "reminder_fire_time",
    "render_reminder",
    "reschedule_reminders",
    "spawn_next_departure",
    "threshold_reached",
]
