"""CRUD and queries for grouped departures."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func
from sqlmodel import col, or_, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.base.crud import CrudBase
from app.features.departure.models import (
    GroupedDeparture,
    GroupedDepartureCreate,
    GroupedDepartureUpdate,
)
from app.features.order.models.order import Order
from app.features.order.models.order_status import OrderStatus

#: Orders that no longer travel with a departure.
DEAD_ORDER_STATUSES: frozenset[str] = frozenset({"Cancelled", "Refunded"})


def utcnow() -> datetime:
    """Aware UTC now — one place to patch in tests."""
    return datetime.now(UTC)


class GroupedDepartureCrud(
    CrudBase[GroupedDeparture, GroupedDepartureCreate, GroupedDepartureUpdate]
):
    """Represents grouped departure crud."""

    async def get_next_open(
        self,
        session: AsyncSession,
        *,
        now: datetime | None = None,
        service_level: str | None = None,
    ) -> GroupedDeparture | None:
        """The open, published departure whose cutoff is the nearest in the future.

        Orders are attached to it at checkout. With ``service_level`` (the
        import mode the order is paid on) a departure of that mode comes
        first, then one carrying no mode: an order paid by sea went with the
        next air departure and showed its date (functional audit, D1).
        Without, the nearest one. ``None`` when no departure is open: the
        shop then behaves exactly as before departures existed.
        """
        statement = select(GroupedDeparture).where(
            col(GroupedDeparture.is_active).is_(True),
            col(GroupedDeparture.is_published).is_(True),
            col(GroupedDeparture.status) == "open",
            col(GroupedDeparture.order_cutoff_at) > (now or utcnow()),
        )
        if service_level:
            statement = statement.where(
                or_(
                    col(GroupedDeparture.service_level) == service_level,
                    col(GroupedDeparture.service_level).is_(None),
                )
            ).order_by(
                col(GroupedDeparture.service_level).is_(None).asc(),
                col(GroupedDeparture.order_cutoff_at).asc(),
            )
        else:
            statement = statement.order_by(col(GroupedDeparture.order_cutoff_at).asc())
        return (await session.exec(statement.limit(1))).first()

    async def order_totals(
        self, session: AsyncSession, departure_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[int, Decimal]]:
        """``{departure_id: (orders_count, orders_total)}`` in one query.

        A cancelled or refunded order is not counted: it travels with no
        departure (one cancelled after its departure closed stays attached,
        for the record)."""
        ids = list(departure_ids)
        if not ids:
            return {}
        dead_status_ids = select(OrderStatus.id).where(
            col(OrderStatus.name).in_(DEAD_ORDER_STATUSES)
        )
        statement = (
            select(
                col(Order.grouped_departure_id),
                func.count(col(Order.id)),
                func.coalesce(func.sum(col(Order.total_amount)), 0),
            )
            .where(
                col(Order.grouped_departure_id).in_(ids),
                col(Order.is_active).is_(True),
                or_(
                    col(Order.order_status_id).is_(None),
                    col(Order.order_status_id).not_in(dead_status_ids),
                ),
            )
            .group_by(col(Order.grouped_departure_id))
        )
        rows = (await session.exec(statement)).all()
        return {row[0]: (int(row[1]), Decimal(row[2])) for row in rows if row[0]}

    async def assign_orders(
        self,
        session: AsyncSession,
        *,
        order_ids: Iterable[uuid.UUID],
        departure_id: uuid.UUID | None,
    ) -> int:
        """Attach (or detach with ``None``) orders to a departure. Returns the
        number of orders updated. Commits."""
        ids = list(order_ids)
        if not ids:
            return 0
        orders = (await session.exec(select(Order).where(col(Order.id).in_(ids)))).all()
        for order in orders:
            order.grouped_departure_id = departure_id
            session.add(order)
        await session.commit()
        return len(orders)


crud_grouped_departure = GroupedDepartureCrud(
    model=GroupedDeparture,
    schema_create=GroupedDepartureCreate,
    schema_update=GroupedDepartureUpdate,
    order_by=col(GroupedDeparture.order_cutoff_at).desc(),
)
