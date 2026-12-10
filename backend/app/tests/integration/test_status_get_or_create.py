"""get_or_create_status on a real database: a status created on the fly is
the seeded row, found again afterwards; an inactive row is not reused."""

from typing import Any

import pytest
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.base.status import get_or_create_status
from app.features.initial_data import (
    _seed_order_statuses,
    _seed_payment_statuses,
    _seed_shipping_statuses,
)
from app.features.order.crud.order_status_crud import crud_order_status
from app.features.order.models.order_status import OrderStatus
from app.features.order.services.status import ALL_ORDER_STATUSES
from app.features.payment.crud.payment_status import crud_payment_status
from app.features.payment.models.payment_status import PaymentStatus
from app.features.payment.statuses import PAYMENT_STATUS_CATALOGUE
from app.features.shipping.crud.status import crud_status_definition
from app.features.shipping.models.status import StatusDefinition
from app.features.shipping.statuses import SHIPPING_STATUS_CATALOGUE

_SHIPPING_COLUMNS = (
    "entity",
    "code",
    "name",
    "description",
    "sequence_order",
    "is_terminal",
    "is_error",
    "ui_color",
    "ui_icon",
)


def _shipping_values(row: StatusDefinition) -> dict[str, Any]:
    return {column: getattr(row, column) for column in _SHIPPING_COLUMNS}


@pytest.mark.asyncio
async def test_shipping_statuses_created_on_the_fly_are_the_seeded_ones(
    db_session: AsyncSession,
) -> None:
    created = {
        (spec["entity"], spec["code"]): await get_or_create_status(
            db_session, crud_status_definition, (spec["entity"], spec["code"])
        )
        for spec in SHIPPING_STATUS_CATALOGUE
    }
    await db_session.flush()

    for spec in SHIPPING_STATUS_CATALOGUE:
        row = created[(spec["entity"], spec["code"])]
        # What the seed wrote before it shared the catalogue with the flows.
        seeded = StatusDefinition.model_validate(spec)
        assert _shipping_values(row) == _shipping_values(seeded)
        assert row.created_at is not None and row.is_active

    # The seed finds them all: no second row.
    await _seed_shipping_statuses(db_session)
    await db_session.flush()
    rows = (await db_session.exec(select(StatusDefinition))).all()
    assert len(rows) == len(SHIPPING_STATUS_CATALOGUE)
    assert {row.id for row in rows} == {row.id for row in created.values()}


@pytest.mark.asyncio
async def test_payment_and_order_statuses_created_on_the_fly_are_the_seeded_ones(
    db_session: AsyncSession,
) -> None:
    cancelled = await get_or_create_status(db_session, crud_payment_status, "Cancelled")
    paid = await get_or_create_status(db_session, crud_order_status, "Paid")
    await db_session.flush()
    assert cancelled.description == PAYMENT_STATUS_CATALOGUE["Cancelled"]
    assert cancelled.created_at is not None and paid.created_at is not None

    await _seed_payment_statuses(db_session)
    await _seed_order_statuses(db_session)
    await db_session.flush()

    payment_rows = (await db_session.exec(select(PaymentStatus))).all()
    assert sorted(row.name for row in payment_rows) == sorted(PAYMENT_STATUS_CATALOGUE)
    for row in payment_rows:
        assert row.description == PAYMENT_STATUS_CATALOGUE[row.name]
    assert cancelled.id in {row.id for row in payment_rows}

    order_rows = (await db_session.exec(select(OrderStatus))).all()
    assert sorted(row.name for row in order_rows) == sorted(ALL_ORDER_STATUSES)
    assert paid.id in {row.id for row in order_rows}


@pytest.mark.asyncio
async def test_a_second_call_returns_the_same_row(db_session: AsyncSession) -> None:
    first = await get_or_create_status(
        db_session, crud_status_definition, ("route_tracking", "cancelled")
    )
    first_voided = await get_or_create_status(db_session, crud_payment_status, "Voided")
    await db_session.flush()

    again = await get_or_create_status(
        db_session, crud_status_definition, ("route_tracking", "cancelled")
    )
    again_voided = await get_or_create_status(db_session, crud_payment_status, "Voided")

    assert again.id == first.id and again_voided.id == first_voided.id
    cancelled_rows = (
        await db_session.exec(
            select(StatusDefinition).where(col(StatusDefinition.code) == "cancelled")
        )
    ).all()
    assert len(cancelled_rows) == 1


@pytest.mark.asyncio
async def test_an_inactive_row_is_not_reused(db_session: AsyncSession) -> None:
    """Each CRUD's lookup keeps its own filter: a status an admin switched off
    is not handed out again, an active one is created beside it."""
    off_leg = StatusDefinition(
        entity="route_tracking", code="shipped", name="Expédiée", is_active=False
    )
    off_payment = PaymentStatus(name="Completed", is_admin_active=False)
    off_order = OrderStatus(name="Delivered", is_active=False)
    db_session.add_all([off_leg, off_payment, off_order])
    await db_session.flush()

    leg = await get_or_create_status(
        db_session, crud_status_definition, ("route_tracking", "shipped")
    )
    payment = await get_or_create_status(db_session, crud_payment_status, "Completed")
    order = await get_or_create_status(db_session, crud_order_status, "Delivered")
    await db_session.flush()

    assert leg.id != off_leg.id and leg.is_active and leg.ui_icon == "flight_takeoff"
    assert payment.id != off_payment.id and payment.is_admin_active
    assert order.id != off_order.id and order.is_active
