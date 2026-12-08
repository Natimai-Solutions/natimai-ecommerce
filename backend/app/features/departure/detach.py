"""Take a cancelled or refunded order out of its grouped departure.

A leaf module (models only): ``order.services.status`` and the payment
handler call it, and ``departure.services`` imports ``order.services.status``,
so living there would make an import cycle.
"""

from __future__ import annotations

from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.departure.models import GroupedDeparture
from app.features.order.models.order import Order

#: Departure statuses an order can still leave (nothing ordered yet).
_DETACHABLE_DEPARTURE_STATUSES = frozenset({"draft", "open"})


async def detach_from_open_departure(session: AsyncSession, *, order: Order) -> bool:
    """Take a cancelled (or fully refunded) order out of its grouped
    departure while that departure is still draft or open: it no longer
    counts in its totals, its threshold or its close. One that already
    closed (the supplier ordered) keeps the order, for the record. No
    commit; returns whether the order was detached."""
    if order.grouped_departure_id is None:
        return False
    departure = await session.get(GroupedDeparture, order.grouped_departure_id)
    if departure is None or departure.status not in _DETACHABLE_DEPARTURE_STATUSES:
        return False
    order.grouped_departure_id = None
    session.add(order)
    return True
