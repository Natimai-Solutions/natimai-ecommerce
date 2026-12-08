"""Integration (real DB): cancelling an order cancels its shipments that have
not left, keeps (and reports) the parcels already with a carrier, and a
cancelled shipment cannot be shipped, delivered or revived afterwards."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.admin_orders import OrderStatusChangeRequest, change_order_status
from app.api.routes.admin_shipping import (
    AddTrackingsRequest,
    ShipRequest,
    add_trackings,
    advance_tracking,
    deliver_tracking,
    order_journey,
    ship_tracking,
)
from app.core.errors import AppError
from app.features.order.models.order import Order
from app.features.order.models.order_status import OrderStatus
from app.features.order.services.customer_actions import (
    cancel_order_by_customer,
    cancellation_refusal,
)
from app.features.shipping.crud.route_tracking import crud_shipping_route_tracking
from app.features.shipping.models.route_tracking import (
    ShippingRouteTracking,
    ShippingRouteTrackingConsolidation,
    ShippingRouteTrackingLogs,
)
from app.features.shipping.models.status import StatusDefinition
from app.handlers.shipping import on_order_cancelled_alert_parcels
from app.outbox.models import OutboxEvent
from app.tests.integration.factories import seed_shipping_scenario


async def _status(session: AsyncSession, entity: str, code: str) -> StatusDefinition:
    found = (
        await session.exec(
            select(StatusDefinition).where(
                col(StatusDefinition.entity) == entity,
                col(StatusDefinition.code) == code,
            )
        )
    ).first()
    if found is None:
        found = StatusDefinition(entity=entity, code=code, name=code)
        session.add(found)
        await session.flush()
    return found


async def _code(session: AsyncSession, status_id: uuid.UUID) -> str:
    status = await session.get(StatusDefinition, status_id)
    assert status is not None
    return status.code


async def _leg(session: AsyncSession, tracking_id: uuid.UUID) -> ShippingRouteTracking:
    leg = (
        await session.exec(
            select(ShippingRouteTracking)
            .where(col(ShippingRouteTracking.id) == tracking_id)
            .execution_options(populate_existing=True)
        )
    ).one()
    return leg


async def _lot(
    session: AsyncSession, lot_id: uuid.UUID
) -> ShippingRouteTrackingConsolidation:
    return (
        await session.exec(
            select(ShippingRouteTrackingConsolidation)
            .where(col(ShippingRouteTrackingConsolidation.id) == lot_id)
            .execution_options(populate_existing=True)
        )
    ).one()


async def _order_status(session: AsyncSession, order_id: uuid.UUID) -> str | None:
    order = (
        await session.exec(
            select(Order)
            .where(col(Order.id) == order_id)
            .execution_options(populate_existing=True)
        )
    ).one()
    status = await session.get(OrderStatus, order.order_status_id)
    return status.name if status else None


async def _admin_cancel(
    session: AsyncSession, order_id: uuid.UUID, admin_id: uuid.UUID
) -> None:
    await change_order_status(
        order_id,
        OrderStatusChangeRequest(status="Cancelled"),
        session,
        cast(Any, SimpleNamespace(id=admin_id)),
    )


async def _logs(session: AsyncSession, tracking_id: uuid.UUID) -> list[Any]:
    return list(
        (
            await session.exec(
                select(ShippingRouteTrackingLogs).where(
                    col(ShippingRouteTrackingLogs.tracking_id) == tracking_id
                )
            )
        ).all()
    )


@pytest.mark.asyncio
async def test_an_admin_cancellation_cancels_the_pending_shipments(
    db_session: AsyncSession,
) -> None:
    seed = await seed_shipping_scenario(db_session, n_trackings=2)
    admin_id, order_id, lot_id = seed.admin.id, seed.order_id, seed.consolidation_id
    await db_session.commit()

    for _ in range(2):  # the second request changes nothing
        await _admin_cancel(db_session, order_id, admin_id)

    assert await _order_status(db_session, order_id) == "Cancelled"
    for tracking_id in seed.tracking_ids:
        leg = await _leg(db_session, tracking_id)
        assert await _code(db_session, leg.status_id) == "cancelled"
        assert leg.consolidation_id is None  # out of the lot: not shipped with it
        logs = await _logs(db_session, tracking_id)
        assert len(logs) == 1  # once, however many times the order is cancelled
        assert logs[0].change_type == "order_cancelled"
        assert logs[0].changed_by == str(admin_id)
        assert logs[0].consolidation_id == lot_id
        assert await _code(db_session, logs[0].from_status_id) == "pending"

    lot = await _lot(db_session, lot_id)
    assert lot.total_orders == 0
    assert await _code(db_session, lot.status_id) == "cancelled"

    # The status is terminal, not an error (no « segment_failure »).
    cancelled = await _status(db_session, "route_tracking", "cancelled")
    assert cancelled.is_terminal is True and cancelled.is_error is False

    # The customer is told by the order's own e-mail, not a shipping one.
    events = (
        await db_session.exec(
            select(OutboxEvent).where(
                col(OutboxEvent.type) == "tracking.status_changed"
            )
        )
    ).all()
    assert events == []

    journey = await order_journey(order_id, db_session, cast(Any, None))
    assert {leg.status_code for leg in journey} == {"cancelled"}
    assert all(leg.is_terminal for leg in journey)


@pytest.mark.asyncio
async def test_a_customer_cancellation_cancels_the_pending_shipments(
    db_session: AsyncSession,
) -> None:
    seed = await seed_shipping_scenario(db_session, n_trackings=1)
    user_id, order_id, lot_id = seed.admin.id, seed.order_id, seed.consolidation_id
    await db_session.commit()

    await cancel_order_by_customer(db_session, order_id=order_id, user_id=user_id)

    assert await _order_status(db_session, order_id) == "Cancelled"
    leg = await _leg(db_session, seed.tracking_ids[0])
    assert await _code(db_session, leg.status_id) == "cancelled"
    assert leg.consolidation_id is None
    logs = await _logs(db_session, leg.id)
    assert [log.changed_by for log in logs] == [str(user_id)]
    lot = await _lot(db_session, lot_id)
    assert await _code(db_session, lot.status_id) == "cancelled"


@pytest.mark.asyncio
async def test_a_lot_shared_with_another_order_keeps_its_other_parcels(
    db_session: AsyncSession,
) -> None:
    seed = await seed_shipping_scenario(db_session, n_trackings=2)
    admin_id, lot_id = seed.admin.id, seed.consolidation_id
    # The second parcel of the lot belongs to another order.
    other_status = await db_session.get(Order, seed.order_id)
    assert other_status is not None
    other = Order(
        user_id=admin_id,
        order_status_id=other_status.order_status_id,
        total_amount=other_status.total_amount,
        subtotal_amount=other_status.subtotal_amount,
    )
    db_session.add(other)
    await db_session.flush()
    shared = await _leg(db_session, seed.tracking_ids[1])
    shared.order_id = other.id
    db_session.add(shared)
    await db_session.commit()

    await _admin_cancel(db_session, seed.order_id, admin_id)

    lot = await _lot(db_session, lot_id)
    assert lot.total_orders == 1
    assert await _code(db_session, lot.status_id) == "pending"
    kept = await _leg(db_session, seed.tracking_ids[1])
    assert kept.consolidation_id == lot_id
    assert await _code(db_session, kept.status_id) == "pending"


@pytest.mark.asyncio
async def test_a_parcel_with_the_carrier_is_kept_and_reported(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Leg 1 (supplier → warehouse) already shipped, leg 2 still waiting."""
    seed = await seed_shipping_scenario(db_session, n_trackings=2)
    admin_id, order_id = seed.admin.id, seed.order_id
    shipped = await _status(db_session, "route_tracking", "shipped")
    await _status(db_session, "route_tracking", "completed")
    first = await _leg(db_session, seed.tracking_ids[0])
    first.status_id = shipped.id
    first.consolidation_id = None
    first.tracking_ref = "CP123456FR"
    db_session.add(first)
    lot = await _lot(db_session, seed.consolidation_id)
    lot.total_orders = 1
    db_session.add(lot)
    await db_session.commit()

    # The customer may no longer cancel: a parcel left.
    order = await db_session.get(Order, order_id)
    assert order is not None
    assert await cancellation_refusal(db_session, order) == "shipped"
    with pytest.raises(AppError) as refused:
        await cancel_order_by_customer(db_session, order_id=order_id, user_id=admin_id)
    assert refused.value.code == "order.cancel_refused"
    assert refused.value.details["reason"] == "shipped"
    await db_session.rollback()

    # The shop may: the parcel stays shipped, the leg after it is cancelled.
    await _admin_cancel(db_session, order_id, admin_id)
    first = await _leg(db_session, seed.tracking_ids[0])
    second = await _leg(db_session, seed.tracking_ids[1])
    assert await _code(db_session, first.status_id) == "shipped"
    assert await _logs(db_session, first.id) == []
    assert await _code(db_session, second.status_id) == "cancelled"

    # The operator is told which parcel to recover (after the commit).
    event = (
        await db_session.exec(
            select(OutboxEvent).where(col(OutboxEvent.type) == "order.status_changed")
        )
    ).one()
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr("app.handlers.shipping.alert", sent)
    await on_order_cancelled_alert_parcels(db_session, event.payload)
    sent.assert_awaited_once()
    args, kwargs = sent.call_args
    assert args == ("shipping.cancelled_order_in_transit",)
    assert kwargs["count"] == 1
    assert kwargs["refs"] == "CP123456FR"

    # « Tronçon suivant » on the shipped leg closes it, without reviving the
    # cancelled one.
    response = await advance_tracking(
        seed.tracking_ids[0], db_session, cast(Any, SimpleNamespace(id=admin_id))
    )
    assert response.has_next is False
    second = await _leg(db_session, seed.tracking_ids[1])
    assert await _code(db_session, second.status_id) == "cancelled"


@pytest.mark.asyncio
async def test_a_cancelled_shipment_cannot_be_shipped_delivered_or_regrouped(
    db_session: AsyncSession,
) -> None:
    seed = await seed_shipping_scenario(db_session, n_trackings=1)
    admin_id, lot_id = seed.admin.id, seed.consolidation_id
    await _status(db_session, "route_tracking", "shipped")
    await _status(db_session, "route_tracking", "delivered")
    await _status(db_session, "route_tracking", "completed")
    await db_session.commit()
    await _admin_cancel(db_session, seed.order_id, admin_id)
    tracking_id = seed.tracking_ids[0]
    admin = cast(Any, SimpleNamespace(id=admin_id))

    with pytest.raises(AppError) as ship:
        await ship_tracking(tracking_id, ShipRequest(), db_session, admin)
    assert ship.value.code == "shipping.tracking.cancelled"
    await db_session.rollback()
    with pytest.raises(AppError) as deliver:
        await deliver_tracking(tracking_id, db_session, admin)
    assert deliver.value.code == "shipping.tracking.cancelled"
    await db_session.rollback()
    with pytest.raises(AppError) as advance:
        await advance_tracking(tracking_id, db_session, admin)
    assert advance.value.code == "shipping.tracking.cancelled"
    await db_session.rollback()
    with pytest.raises(ValueError):
        await crud_shipping_route_tracking.activate_next_route(
            session=db_session, current_tracking_id=tracking_id
        )
    await db_session.rollback()

    await add_trackings(
        lot_id, AddTrackingsRequest(tracking_ids=[tracking_id]), db_session, admin
    )
    leg = await _leg(db_session, tracking_id)
    assert leg.consolidation_id is None
    assert await _code(db_session, leg.status_id) == "cancelled"


@pytest.mark.asyncio
async def test_finished_legs_are_left_as_history(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await seed_shipping_scenario(db_session, n_trackings=2)
    admin_id, order_id = seed.admin.id, seed.order_id
    completed = await _status(db_session, "route_tracking", "completed")
    delivered = await _status(db_session, "route_tracking", "delivered")
    for tracking_id, status in zip(
        seed.tracking_ids, (completed, delivered), strict=True
    ):
        leg = await _leg(db_session, tracking_id)
        leg.status_id = status.id
        leg.consolidation_id = None
        db_session.add(leg)
    await db_session.commit()

    await _admin_cancel(db_session, order_id, admin_id)

    codes = [
        await _code(db_session, (await _leg(db_session, t)).status_id)
        for t in seed.tracking_ids
    ]
    assert codes == ["completed", "delivered"]
    # Nothing with a carrier: no alert.
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr("app.handlers.shipping.alert", sent)
    await on_order_cancelled_alert_parcels(
        db_session, {"order_id": str(order_id), "new_status": "Cancelled"}
    )
    sent.assert_not_awaited()
