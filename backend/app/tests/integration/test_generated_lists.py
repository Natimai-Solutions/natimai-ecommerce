"""Integration tests (real DB): the generated order list (a customer's own
active orders, counted in all, not page by page; every order for a
superuser), :func:`fetch_page` and ``CrudBase.count`` on ordered
statements."""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.base_router import ListQuery
from app.api.pagination import Pagination, fetch_page
from app.api.routes.order import router as order_router
from app.features.order.crud.order_crud import crud_order
from app.features.order.models.order import Order
from app.features.order.models.order_status import OrderStatus
from app.features.user.models.user import User

START = datetime.datetime(2026, 11, 1, tzinfo=datetime.UTC)


async def _seed(session: AsyncSession) -> tuple[User, User, User]:
    """A customer with 5 active orders (one a day) and an archived one, a
    neighbour with 2 orders, and a superuser."""
    customer, neighbour, admin = (
        User(
            email=f"{name}+{uuid.uuid4().hex[:8]}@test.local",
            is_active=True,
            is_superuser=name == "admin",
            hashed_password="x",
        )
        for name in ("client", "voisin", "admin")
    )
    status = OrderStatus(name="Pending")
    session.add_all([customer, neighbour, admin, status])
    await session.flush()

    def order(owner: User, number: str, day: int, **values: Any) -> Order:
        return Order(
            user_id=owner.id,
            order_status_id=status.id,
            order_number=number,
            total_amount=Decimal(100 * day),
            created_at=START + datetime.timedelta(days=day),
            **values,
        )

    session.add_all(
        [order(customer, f"CMD-{day}", day) for day in range(1, 6)]
        + [
            order(customer, "CMD-ARCHIVED", 6, is_active=False),
            order(neighbour, "CMD-V1", 1),
            order(neighbour, "CMD-V2", 2),
        ]
    )
    await session.flush()
    return customer, neighbour, admin


async def _list(session: AsyncSession, user: User, query: ListQuery) -> dict[str, Any]:
    read_multi = order_router.generate_read_multi_endpoint()
    result: dict[str, Any] = await read_multi(
        session=session, query=query, filter=None, current_user=user
    )
    return result


@pytest.mark.asyncio
async def test_a_customer_pages_through_their_own_active_orders(
    db_session: AsyncSession,
) -> None:
    customer, _neighbour, _admin = await _seed(db_session)

    first = await _list(db_session, customer, ListQuery(page=Pagination(0, 2)))
    second = await _list(db_session, customer, ListQuery(page=Pagination(2, 2)))

    # Most recent first; the count is every order of theirs, not the page.
    assert [o.order_number for o in first["data"]] == ["CMD-5", "CMD-4"]
    assert [o.order_number for o in second["data"]] == ["CMD-3", "CMD-2"]
    assert first["count"] == second["count"] == 5


@pytest.mark.asyncio
async def test_a_customer_sorts_their_orders(db_session: AsyncSession) -> None:
    customer, _neighbour, _admin = await _seed(db_session)

    listing = await _list(
        db_session,
        customer,
        ListQuery(page=Pagination(0, 10), sort_by="total_amount"),
    )

    assert [o.order_number for o in listing["data"]] == [
        "CMD-1",
        "CMD-2",
        "CMD-3",
        "CMD-4",
        "CMD-5",
    ]


@pytest.mark.asyncio
async def test_a_superuser_lists_every_order(db_session: AsyncSession) -> None:
    _customer, _neighbour, admin = await _seed(db_session)

    listing = await _list(
        db_session,
        admin,
        ListQuery(page=Pagination(0, 3), sort_by="order_number", descending=True),
    )

    assert listing["count"] == 8
    assert [o.order_number for o in listing["data"]] == [
        "CMD-V2",
        "CMD-V1",
        "CMD-ARCHIVED",
    ]


@pytest.mark.asyncio
async def test_fetch_page_counts_every_match_and_reads_one_page(
    db_session: AsyncSession,
) -> None:
    customer, _neighbour, _admin = await _seed(db_session)
    statement = (
        select(Order)
        .where(col(Order.user_id) == customer.id)
        .order_by(col(Order.created_at))
    )

    rows, count = await fetch_page(
        db_session,
        statement,
        Pagination(skip=1, limit=2),
        [col(Order.order_number).desc(), col(Order.id)],
    )

    assert count == 6
    # CMD-ARCHIVED, then CMD-5, CMD-4…: the page skips the first one.
    assert [o.order_number for o in rows] == ["CMD-5", "CMD-4"]


@pytest.mark.asyncio
async def test_crud_count_ignores_the_order(db_session: AsyncSession) -> None:
    customer, _neighbour, _admin = await _seed(db_session)
    statement = (
        select(Order)
        .where(col(Order.user_id) == customer.id)
        .order_by(col(Order.created_at).desc())
    )

    assert await crud_order.count(db_session, statement) == 6
