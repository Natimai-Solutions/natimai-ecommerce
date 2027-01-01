"""Integration (real DB): cancelling an order cancels its shipments that have
not left, keeps (and reports) the parcels already with a carrier, and a
cancelled shipment cannot be shipped, delivered or revived afterwards."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.admin_orders import OrderStatusChangeRequest, change_order_status
from app.api.routes.admin_shipping import (
    AddTrackingsRequest,
    AdvanceConsolidationRequest,
    CancelTrackingRequest,
    ShipRequest,
    add_trackings,
    advance_consolidation,
    advance_tracking,
    cancel_tracking,
    deliver_consolidation,
    deliver_tracking,
    list_consolidations,
    list_pending_grouping,
    order_journey,
    ship_consolidation,
    ship_tracking,
)
from app.core.errors import AppError
from app.features.departure.crud import crud_grouped_departure
from app.features.departure.models import GroupedDeparture
from app.features.order.models.order import Order
from app.features.order.models.order_status import OrderStatus
from app.features.order.services import customer_actions
from app.features.order.services.customer_actions import (
    cancel_order_by_customer,
    cancellation_refusal,
)
from app.features.payment.models.payment import Payment
from app.features.shipping.crud.route_tracking import crud_shipping_route_tracking
from app.features.shipping.models.route_tracking import (
    ShippingRouteTracking,
    ShippingRouteTrackingConsolidation,
    ShippingRouteTrackingLogs,
)
from app.features.shipping.models.status import StatusDefinition
from app.features.shipping.services.cancellation import (
    TrackingCancelledError,
    order_has_shipped_parcels,
)
from app.handlers.payment import on_payment_refunded
from app.handlers.shipping import on_order_cancelled_alert_parcels
from app.outbox.models import OutboxEvent
from app.tests.factories import seed_shipping_scenario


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
    seed = await seed_shipping_scenario(db_session, n_trackings=1, status="Pending")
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
    seed = await seed_shipping_scenario(db_session, n_trackings=2, status="Pending")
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
    with pytest.raises(TrackingCancelledError):
        await crud_shipping_route_tracking.activate_next_route(
            session=db_session, current_tracking_id=tracking_id
        )
    await db_session.rollback()

    # Its lot was emptied and cancelled: refused. Into another lot: skipped.
    with pytest.raises(AppError) as filled:
        await add_trackings(
            lot_id, AddTrackingsRequest(tracking_ids=[tracking_id]), db_session, admin
        )
    assert filled.value.code == "shipping.consolidation.cancelled"
    await db_session.rollback()
    old_lot = await _lot(db_session, lot_id)
    other = ShippingRouteTrackingConsolidation(
        route_id=old_lot.route_id,
        name="Lot 2",
        consolidation_code=f"CONS-{uuid.uuid4().hex[:8].upper()}",
        status_id=(await _status(db_session, "consolidation", "pending")).id,
    )
    db_session.add(other)
    await db_session.flush()
    other_id = other.id
    await db_session.commit()
    await add_trackings(
        other_id, AddTrackingsRequest(tracking_ids=[tracking_id]), db_session, admin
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


async def _set_order_status(
    session: AsyncSession, order_id: uuid.UUID, name: str
) -> None:
    status = (
        await session.exec(select(OrderStatus).where(col(OrderStatus.name) == name))
    ).first()
    if status is None:
        status = OrderStatus(name=name)
        session.add(status)
        await session.flush()
    order = await session.get(Order, order_id)
    assert order is not None
    order.order_status_id = status.id
    session.add(order)


async def _departure(session: AsyncSession, status: str) -> GroupedDeparture:
    departure = GroupedDeparture(
        name=f"Départ {status}",
        order_cutoff_at=datetime.now(UTC) + timedelta(days=3),
        status=status,
        is_published=True,
    )
    session.add(departure)
    await session.flush()
    return departure


@pytest.mark.asyncio
async def test_a_full_refund_cancels_the_pending_shipments(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A paid order refunded in full moves to « Refunded » outside
    ``set_order_status``: its legs that have not left are cancelled all the
    same, and it leaves its open departure."""
    seed = await seed_shipping_scenario(db_session, n_trackings=2)
    admin_id, order_id, lot_id = seed.admin.id, seed.order_id, seed.consolidation_id
    await _set_order_status(db_session, order_id, "Paid")
    departure = await _departure(db_session, "open")
    departure_id = departure.id
    order = await db_session.get(Order, order_id)
    assert order is not None
    order.grouped_departure_id = departure_id
    order.total_amount = Decimal("163800")
    db_session.add(order)
    payment = Payment(
        order_id=order_id,
        user_id=admin_id,
        amount=Decimal("163800"),
        provider_code="manual_cash",
    )
    db_session.add(payment)
    await db_session.flush()
    payment_id = payment.id
    await db_session.commit()
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr("app.handlers.payment.alert", sent)

    await on_payment_refunded(
        db_session,
        {
            "order_id": str(order_id),
            "payment_id": str(payment_id),
            "fully_refunded": True,
            "amount": "163800",
        },
    )

    assert await _order_status(db_session, order_id) == "Refunded"
    for tracking_id in seed.tracking_ids:
        leg = await _leg(db_session, tracking_id)
        assert await _code(db_session, leg.status_id) == "cancelled"
        assert leg.consolidation_id is None
        assert [log.changed_by for log in await _logs(db_session, leg.id)] == ["system"]
    assert await _code(db_session, (await _lot(db_session, lot_id)).status_id) == (
        "cancelled"
    )
    refunded = (
        await db_session.exec(
            select(Order)
            .where(col(Order.id) == order_id)
            .execution_options(populate_existing=True)
        )
    ).one()
    assert refunded.grouped_departure_id is None
    sent.assert_not_awaited()  # no parcel with a carrier


@pytest.mark.asyncio
async def test_a_full_refund_after_delivery_keeps_the_history(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await seed_shipping_scenario(db_session, n_trackings=1)
    order_id = seed.order_id
    await _set_order_status(db_session, order_id, "Delivered")
    delivered = await _status(db_session, "route_tracking", "delivered")
    leg = await _leg(db_session, seed.tracking_ids[0])
    leg.status_id = delivered.id
    leg.consolidation_id = None
    db_session.add(leg)
    payment = Payment(
        order_id=order_id,
        user_id=seed.admin.id,
        amount=Decimal("1000"),
        provider_code="manual_cash",
    )
    db_session.add(payment)
    await db_session.flush()
    payment_id = payment.id
    await db_session.commit()
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr("app.handlers.payment.alert", sent)

    await on_payment_refunded(
        db_session,
        {
            "order_id": str(order_id),
            "payment_id": str(payment_id),
            "fully_refunded": True,
            "amount": "1000",
        },
    )

    leg = await _leg(db_session, seed.tracking_ids[0])
    assert await _code(db_session, leg.status_id) == "delivered"
    assert await _logs(db_session, leg.id) == []
    sent.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_cancelled_order_leaves_its_open_departure(
    db_session: AsyncSession,
) -> None:
    """Out of an open departure: no longer in its count, total or close. One
    that already closed keeps it attached (the supplier was ordered from),
    without counting it."""
    seed = await seed_shipping_scenario(db_session, n_trackings=1)
    admin_id, order_id = seed.admin.id, seed.order_id
    open_departure = await _departure(db_session, "open")
    open_id = open_departure.id
    order = await db_session.get(Order, order_id)
    assert order is not None
    order.grouped_departure_id = open_id
    order.total_amount = Decimal("163800")
    db_session.add(order)
    await db_session.commit()
    assert (await crud_grouped_departure.order_totals(db_session, [open_id]))[
        open_id
    ] == (1, Decimal("163800"))

    await _admin_cancel(db_session, order_id, admin_id)

    cancelled = (
        await db_session.exec(
            select(Order)
            .where(col(Order.id) == order_id)
            .execution_options(populate_existing=True)
        )
    ).one()
    assert cancelled.grouped_departure_id is None
    assert await crud_grouped_departure.order_totals(db_session, [open_id]) == {}

    # Already cancelled and attached to a closed departure (cancelled before
    # this change, or after the close): kept, but not counted.
    closed = await _departure(db_session, "closed")
    closed_id = closed.id
    cancelled.grouped_departure_id = closed_id
    db_session.add(cancelled)
    await db_session.commit()
    assert await crud_grouped_departure.order_totals(db_session, [closed_id]) == {}


@pytest.mark.asyncio
async def test_a_parcel_shipped_during_a_customer_cancellation_keeps_the_order(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first check (unlocked) saw nothing shipped; the parcel left before
    the order was cancelled: the locked check refuses, nothing changes."""
    seed = await seed_shipping_scenario(db_session, n_trackings=1, status="Pending")
    user_id, order_id = seed.admin.id, seed.order_id
    shipped = await _status(db_session, "route_tracking", "shipped")
    leg = await _leg(db_session, seed.tracking_ids[0])
    leg.status_id = shipped.id
    db_session.add(leg)
    await db_session.commit()

    async def stale_unless_locked(
        session: AsyncSession, *, order_id: uuid.UUID, lock: bool = False
    ) -> bool:
        if not lock:
            return False  # what the refusal read before the shipment
        return await order_has_shipped_parcels(session, order_id=order_id, lock=True)

    monkeypatch.setattr(
        customer_actions, "order_has_shipped_parcels", stale_unless_locked
    )
    with pytest.raises(AppError) as refused:
        await cancel_order_by_customer(db_session, order_id=order_id, user_id=user_id)
    assert refused.value.code == "order.cancel_refused"
    assert refused.value.details["reason"] == "shipped"
    await db_session.rollback()
    assert await _order_status(db_session, order_id) == "Pending"
    leg = await _leg(db_session, seed.tracking_ids[0])
    assert await _code(db_session, leg.status_id) == "shipped"


@pytest.mark.asyncio
async def test_advancing_reads_the_leg_fresh(db_session: AsyncSession) -> None:
    """A cancellation committed after the leg was loaded in the session is
    seen: the forced « completed » does not overwrite it."""
    seed = await seed_shipping_scenario(db_session, n_trackings=1)
    await _status(db_session, "route_tracking", "completed")
    cancelled = await _status(db_session, "route_tracking", "cancelled")
    seed_leg_id = seed.tracking_ids[0]
    cancelled_id = cancelled.id
    await db_session.commit()
    cached = await db_session.get(ShippingRouteTracking, seed_leg_id)
    assert cached is not None  # in the identity map, still « pending »
    # Another transaction cancels it (no ORM synchronisation).
    connection = await db_session.connection()
    await connection.execute(
        text("UPDATE shipping_route_trackings SET status_id = :s WHERE id = :i"),
        {"s": cancelled_id, "i": seed_leg_id},
    )
    await db_session.commit()

    with pytest.raises(TrackingCancelledError):
        await crud_shipping_route_tracking.activate_next_route(
            session=db_session, current_tracking_id=seed_leg_id
        )
    await db_session.rollback()
    leg = await _leg(db_session, seed_leg_id)
    assert leg.status_id == cancelled_id


@pytest.mark.asyncio
async def test_a_cancelled_lot_cannot_be_shipped_delivered_advanced_or_filled(
    db_session: AsyncSession,
) -> None:
    seed = await seed_shipping_scenario(db_session, n_trackings=1)
    admin_id, lot_id = seed.admin.id, seed.consolidation_id
    await db_session.commit()
    await _admin_cancel(db_session, seed.order_id, admin_id)
    admin = cast(Any, SimpleNamespace(id=admin_id))
    assert await _code(db_session, (await _lot(db_session, lot_id)).status_id) == (
        "cancelled"
    )

    calls: tuple[Callable[[], Awaitable[object]], ...] = (
        lambda: ship_consolidation(lot_id, ShipRequest(), db_session, admin),
        lambda: deliver_consolidation(lot_id, db_session, admin),
        lambda: advance_consolidation(
            lot_id, AdvanceConsolidationRequest(), db_session, admin
        ),
        lambda: add_trackings(
            lot_id,
            AddTrackingsRequest(tracking_ids=list(seed.tracking_ids)),
            db_session,
            admin,
        ),
    )
    for call in calls:
        with pytest.raises(AppError) as refused:
            await call()
        assert refused.value.code == "shipping.consolidation.cancelled"
        assert refused.value.status_code == 409
        await db_session.rollback()
    assert await _code(db_session, (await _lot(db_session, lot_id)).status_id) == (
        "cancelled"
    )


@pytest.mark.asyncio
async def test_a_lot_action_skips_a_leg_cancelled_meanwhile(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lot's legs were listed before one of them was cancelled with its
    order: ship-all ships the others instead of failing halfway."""
    seed = await seed_shipping_scenario(db_session, n_trackings=2)
    admin_id, lot_id = seed.admin.id, seed.consolidation_id
    await _status(db_session, "route_tracking", "shipped")
    await _status(db_session, "consolidation", "shipped")
    cancelled = await _status(db_session, "route_tracking", "cancelled")
    late = await _leg(db_session, seed.tracking_ids[1])
    late.status_id = cancelled.id  # left in the lot: the stale list sees it
    db_session.add(late)
    await db_session.commit()

    async def stale_list(_session: Any, trackings: list[Any]) -> list[uuid.UUID]:
        return [t.id for t in trackings]

    monkeypatch.setattr("app.api.routes.admin_shipping._live_tracking_ids", stale_list)
    response = await ship_consolidation(
        lot_id,
        ShipRequest(tracking_ref="CP1"),
        db_session,
        cast(Any, SimpleNamespace(id=admin_id)),
    )
    assert response.message == "1 tracking(s) marked shipped"
    codes = [
        await _code(db_session, (await _leg(db_session, t)).status_id)
        for t in seed.tracking_ids
    ]
    assert codes == ["shipped", "cancelled"]
    assert await _code(db_session, (await _lot(db_session, lot_id)).status_id) == (
        "shipped"
    )


async def _ship_lot_and_legs(session: AsyncSession, seed: Any) -> None:
    """Every leg of the seeded lot, and the lot, are with the carrier."""
    shipped = await _status(session, "route_tracking", "shipped")
    lot_shipped = await _status(session, "consolidation", "shipped")
    for tracking_id in seed.tracking_ids:
        leg = await _leg(session, tracking_id)
        leg.status_id = shipped.id
        session.add(leg)
    lot = await _lot(session, seed.consolidation_id)
    lot.status_id = lot_shipped.id
    session.add(lot)


@pytest.mark.asyncio
async def test_a_shipped_parcel_of_a_cancelled_order_is_cancelled_by_hand(
    db_session: AsyncSession,
) -> None:
    """The order's cancellation keeps the parcels of a shipped lot; once
    recovered, staff cancel each by hand: it leaves the lot, and the lot is
    cancelled with its last parcel."""
    seed = await seed_shipping_scenario(db_session, n_trackings=2)
    admin_id, order_id, lot_id = seed.admin.id, seed.order_id, seed.consolidation_id
    await _ship_lot_and_legs(db_session, seed)
    await db_session.commit()
    await _admin_cancel(db_session, order_id, admin_id)
    admin = cast(Any, SimpleNamespace(id=admin_id))
    first_id, second_id = seed.tracking_ids

    # Kept by the cancellation, and shown as such.
    assert await _code(db_session, (await _leg(db_session, first_id)).status_id) == (
        "shipped"
    )
    lots = await list_consolidations(db_session, admin)
    row = next(item for item in lots if item.id == lot_id)
    assert {leg.tracking_id for leg in row.ended_order_legs} == {first_id, second_id}
    assert {leg.order_status for leg in row.ended_order_legs} == {"Cancelled"}
    journey = await order_journey(order_id, db_session, admin)
    assert all(leg.can_cancel_by_hand for leg in journey)

    response = await cancel_tracking(
        first_id, CancelTrackingRequest(reason="Colis récupéré"), db_session, admin
    )
    assert response.cancelled is True
    first = await _leg(db_session, first_id)
    assert await _code(db_session, first.status_id) == "cancelled"
    assert first.consolidation_id is None
    logs = await _logs(db_session, first_id)
    assert len(logs) == 1
    assert logs[0].change_type == "cancelled_by_hand"
    assert logs[0].changed_by == str(admin_id)
    assert logs[0].reason == "Colis récupéré"
    assert logs[0].consolidation_id == lot_id
    assert await _code(db_session, logs[0].from_status_id) == "shipped"
    lot = await _lot(db_session, lot_id)
    assert lot.total_orders == 1
    assert await _code(db_session, lot.status_id) == "shipped"  # still holds one

    # Twice: nothing more happens (a double click, two staff members).
    again = await cancel_tracking(first_id, CancelTrackingRequest(), db_session, admin)
    assert again.cancelled is False
    assert len(await _logs(db_session, first_id)) == 1

    await cancel_tracking(second_id, CancelTrackingRequest(), db_session, admin)
    lot = await _lot(db_session, lot_id)
    assert lot.total_orders == 0
    assert await _code(db_session, lot.status_id) == "cancelled"
    second_logs = await _logs(db_session, second_id)
    assert second_logs[0].reason == "Parcel recovered or stopped"
    lots = await list_consolidations(db_session, admin)
    row = next(item for item in lots if item.id == lot_id)
    assert row.ended_order_legs == []
    journey = await order_journey(order_id, db_session, admin)
    assert not any(leg.can_cancel_by_hand for leg in journey)
    # No shipping e-mail: the order's own one told the customer.
    events = (
        await db_session.exec(
            select(OutboxEvent).where(
                col(OutboxEvent.type) == "tracking.status_changed"
            )
        )
    ).all()
    assert events == []


@pytest.mark.asyncio
async def test_a_parcel_of_a_running_order_cannot_be_cancelled_by_hand(
    db_session: AsyncSession,
) -> None:
    seed = await seed_shipping_scenario(db_session, n_trackings=1)
    admin_id, lot_id = seed.admin.id, seed.consolidation_id
    await _ship_lot_and_legs(db_session, seed)
    await db_session.commit()
    admin = cast(Any, SimpleNamespace(id=admin_id))

    pending = await list_pending_grouping(db_session, admin)
    assert all(item.order_status == "Pending" for item in pending)
    journey = await order_journey(seed.order_id, db_session, admin)
    assert not any(leg.can_cancel_by_hand for leg in journey)

    with pytest.raises(AppError) as refused:
        await cancel_tracking(
            seed.tracking_ids[0], CancelTrackingRequest(), db_session, admin
        )
    assert refused.value.code == "shipping.tracking.order_active"
    assert refused.value.status_code == 409
    await db_session.rollback()
    leg = await _leg(db_session, seed.tracking_ids[0])
    assert await _code(db_session, leg.status_id) == "shipped"
    assert leg.consolidation_id == lot_id
    assert await _logs(db_session, leg.id) == []


@pytest.mark.asyncio
async def test_a_delivered_parcel_of_a_refunded_order_is_not_cancelled_by_hand(
    db_session: AsyncSession,
) -> None:
    """Refunded counts as ended (its other parcel can be cancelled), but a
    delivered leg is history."""
    seed = await seed_shipping_scenario(db_session, n_trackings=2)
    admin_id = seed.admin.id
    delivered = await _status(db_session, "route_tracking", "delivered")
    delivered.is_terminal = True
    db_session.add(delivered)
    shipped = await _status(db_session, "route_tracking", "shipped")
    first = await _leg(db_session, seed.tracking_ids[0])
    first.status_id = delivered.id
    first.consolidation_id = None
    db_session.add(first)
    second = await _leg(db_session, seed.tracking_ids[1])
    second.status_id = shipped.id
    second.consolidation_id = None
    db_session.add(second)
    lot = await _lot(db_session, seed.consolidation_id)
    lot.total_orders = 0
    db_session.add(lot)
    await _set_order_status(db_session, seed.order_id, "Refunded")
    await db_session.commit()
    admin = cast(Any, SimpleNamespace(id=admin_id))

    pending = await list_pending_grouping(db_session, admin)
    assert {item.order_status for item in pending} == {"Refunded"}
    journey = await order_journey(seed.order_id, db_session, admin)
    assert [leg.can_cancel_by_hand for leg in journey] == [False, True]

    with pytest.raises(AppError) as refused:
        await cancel_tracking(
            seed.tracking_ids[0], CancelTrackingRequest(), db_session, admin
        )
    assert refused.value.code == "shipping.tracking.finished"
    assert refused.value.status_code == 409
    await db_session.rollback()
    first = await _leg(db_session, seed.tracking_ids[0])
    assert await _code(db_session, first.status_id) == "delivered"

    response = await cancel_tracking(
        seed.tracking_ids[1], CancelTrackingRequest(), db_session, admin
    )
    assert response.cancelled is True
    second = await _leg(db_session, seed.tracking_ids[1])
    assert await _code(db_session, second.status_id) == "cancelled"
