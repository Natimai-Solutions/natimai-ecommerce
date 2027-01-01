"""Integration (real DB): an order and the legs of its journey follow each
other. Nothing leaves before the order is paid, « Deliver » waits for the
goods, the last delivery delivers the order, and the customer reads none of
the shop's working texts."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.admin_orders import OrderStatusChangeRequest, change_order_status
from app.api.routes.admin_shipping import (
    AddTrackingsRequest,
    AdvanceConsolidationRequest,
    ShipRequest,
    add_trackings,
    advance_consolidation,
    advance_tracking,
    deliver_consolidation,
    deliver_tracking,
    list_consolidations,
    list_pending_grouping,
    order_journey,
    ship_consolidation,
    ship_tracking,
)
from app.api.routes.orders_me import _tracking_for
from app.core.errors import AppError
from app.features.order.models.order import Order
from app.features.order.models.order_status import OrderStatus
from app.features.order.services.status import (
    AWAITING_MONEY_STATUSES,
    propagate_departure_status,
)
from app.features.payment.services import authorizations
from app.features.shipping.models.route_tracking import (
    ShippingRouteTracking,
    ShippingRouteTrackingConsolidation,
    ShippingRouteTrackingLogs,
)
from app.features.shipping.models.status import StatusDefinition, StatusTransition
from app.handlers import order as order_handlers
from app.handlers.payment import on_order_status_changed_capture_or_void
from app.handlers.supplier_order import on_supplier_order_shipped
from app.outbox.models import OutboxEvent
from app.tests import factories as f

pytestmark = pytest.mark.asyncio


async def _shop(s: AsyncSession) -> SimpleNamespace:
    """A supplier, the shop's warehouse, one import route and one delivery."""
    admin = await f.make_admin(s)
    buyer = await f.make_user(s)
    supplier = await f.make_place(s, "Supplier", type="supplier", country="FR")
    warehouse = await f.make_place(s, "Warehouse", is_warehouse=True)
    customer = await f.make_place(s, "Customer", type="address")
    for code in ("pending", "in_progress", "shipped", "completed", "delivered"):
        await f.status_definition(s, "route_tracking", code)
    for code in ("pending", "shipped", "delivered"):
        await f.status_definition(s, "consolidation", code)
    shop = SimpleNamespace(
        admin=cast(Any, SimpleNamespace(id=admin.id)),
        buyer=buyer,
        address=(await f.make_address(s, buyer)).id,
        supplier=supplier.id,
        sea=(await f.make_route(s, supplier, warehouse, name="sea")).id,
        home=(
            await f.make_route(
                s, warehouse, customer, name="home", mode="road", is_to_customer=True
            )
        ).id,
        direct=(
            await f.make_route(
                s, supplier, customer, name="direct", mode="air", is_to_customer=True
            )
        ).id,
    )
    return shop


async def _order(
    s: AsyncSession,
    shop: SimpleNamespace,
    *routes: str,
    status: str = "Paid",
    **kw: Any,
) -> SimpleNamespace:
    """An order whose journey takes ``routes``, every leg pending."""
    await s.refresh(shop.buyer)  # the previous action's commit expired it
    order = await f.make_order(s, shop.buyer, status=status, **kw)
    pending = await f.status_definition(s, "route_tracking", "pending")
    legs = [
        ShippingRouteTracking(
            order_id=order.id,
            route_id=getattr(shop, route),
            status_id=pending.id,
            address_id=shop.address,
            sequence_order=position,
            selected_at=datetime.now(UTC),
        )
        for position, route in enumerate(routes, start=1)
    ]
    s.add_all(legs)
    await s.flush()
    made = SimpleNamespace(id=order.id, legs=[leg.id for leg in legs])
    await s.commit()
    return made


async def _lot(s: AsyncSession, route_id: uuid.UUID, *legs: uuid.UUID) -> uuid.UUID:
    pending = await f.status_definition(s, "consolidation", "pending")
    lot = ShippingRouteTrackingConsolidation(
        route_id=route_id,
        name="Internal name",
        consolidation_code=f.unique("CONS-"),
        status_id=pending.id,
        total_orders=len(legs),
    )
    s.add(lot)
    await s.flush()
    lot_id = lot.id
    for leg_id in legs:
        leg = await s.get(ShippingRouteTracking, leg_id, populate_existing=True)
        assert leg is not None
        leg.consolidation_id = lot_id
        s.add(leg)
    await s.commit()
    return lot_id


async def _codes(s: AsyncSession, order: SimpleNamespace) -> list[str]:
    rows = await s.exec(
        select(StatusDefinition.code)
        .join(
            ShippingRouteTracking,
            col(ShippingRouteTracking.status_id) == col(StatusDefinition.id),
        )
        .where(col(ShippingRouteTracking.order_id) == order.id)
        .order_by(col(ShippingRouteTracking.sequence_order))
    )
    return list(rows.all())


async def _lot_code(s: AsyncSession, lot_id: uuid.UUID) -> str:
    return (
        await s.exec(
            select(StatusDefinition.code)
            .join(
                ShippingRouteTrackingConsolidation,
                col(ShippingRouteTrackingConsolidation.status_id)
                == col(StatusDefinition.id),
            )
            .where(col(ShippingRouteTrackingConsolidation.id) == lot_id)
        )
    ).one()


async def _status(s: AsyncSession, order: SimpleNamespace) -> tuple[str, bool]:
    """(status, whether the withdrawal period has started)."""
    row = await s.get(Order, order.id, populate_existing=True)
    assert row is not None
    status = await s.get(OrderStatus, row.order_status_id)
    assert status is not None
    return status.name, row.delivered_at is not None


async def _events(s: AsyncSession, type_: str) -> list[dict[str, Any]]:
    rows = await s.exec(select(OutboxEvent).where(col(OutboxEvent.type) == type_))
    return [event.payload for event in rows.all()]


async def _set(s: AsyncSession, shop: Any, order: Any, status: str) -> None:
    await change_order_status(
        order.id, OrderStatusChangeRequest(status=status), s, shop.admin
    )


# --- Delivered --------------------------------------------------------------


async def test_the_last_delivery_delivers_the_order(db_session: AsyncSession) -> None:
    """A delivered parcel left the order « Paid »: no delivery date, so no
    return possible. One e-mail, the order's."""
    shop = await _shop(db_session)
    order = await _order(db_session, shop, "sea", "home")
    await advance_tracking(order.legs[0], db_session, shop.admin)
    await deliver_tracking(order.legs[1], db_session, shop.admin)

    assert await _codes(db_session, order) == ["completed", "delivered"]
    assert await _status(db_session, order) == ("Delivered", True)
    assert [
        e["new_status"] for e in await _events(db_session, "order.status_changed")
    ] == ["Delivered"]
    assert [
        e["status_code"] for e in await _events(db_session, "tracking.status_changed")
    ] == ["in_progress"]


async def test_a_first_parcel_of_two_does_not_deliver_the_order(
    db_session: AsyncSession,
) -> None:
    """Goods sent straight by the supplier wait for no other leg; the order
    waits for all of them."""
    shop = await _shop(db_session)
    order = await _order(db_session, shop, "sea", "direct", "home")
    await deliver_tracking(order.legs[1], db_session, shop.admin)
    assert await _status(db_session, order) == ("Paid", False)
    assert len(await _events(db_session, "tracking.status_changed")) == 1

    await advance_tracking(order.legs[0], db_session, shop.admin)
    await deliver_tracking(order.legs[2], db_session, shop.admin)
    assert await _status(db_session, order) == ("Delivered", True)


async def test_deliver_waits_for_the_goods(db_session: AsyncSession) -> None:
    shop = await _shop(db_session)
    order = await _order(db_session, shop, "sea", "home")
    for leg, code in zip(
        order.legs,
        ("shipping.deliver.not_last_leg", "shipping.deliver.not_arrived"),
        strict=True,
    ):
        with pytest.raises(AppError) as refused:
            await deliver_tracking(leg, db_session, shop.admin)
        assert (refused.value.status_code, refused.value.code) == (409, code)
        await db_session.rollback()
    assert await _codes(db_session, order) == ["pending", "pending"]
    assert await _events(db_session, "tracking.status_changed") == []

    rows = await list_pending_grouping(db_session, shop.admin)
    assert [(r.is_final_leg, r.can_deliver) for r in rows] == [
        (False, False),
        (True, False),
    ]
    await advance_tracking(order.legs[0], db_session, shop.admin)
    legs = await order_journey(order.id, db_session, shop.admin)
    assert [leg.can_deliver for leg in legs] == [False, True]


async def test_a_delivery_the_shop_arranges_ends_at_its_last_leg(
    db_session: AsyncSession,
) -> None:
    shop = await _shop(db_session)
    order = await _order(db_session, shop, "sea")
    await deliver_tracking(order.legs[0], db_session, shop.admin)
    assert await _status(db_session, order) == ("Delivered", True)


async def test_a_leg_already_on_its_way_is_not_taken_back(
    db_session: AsyncSession,
) -> None:
    """Handed over before the import leg was closed: closing it does not put
    the delivery back « in progress »."""
    shop = await _shop(db_session)
    order = await _order(db_session, shop, "sea", "home")
    await ship_tracking(
        order.legs[1], ShipRequest(tracking_ref="R1"), db_session, shop.admin
    )
    await advance_tracking(order.legs[0], db_session, shop.admin)
    assert await _codes(db_session, order) == ["completed", "shipped"]


# --- Lots -------------------------------------------------------------------


async def test_an_import_lot_cannot_be_delivered(db_session: AsyncSession) -> None:
    shop = await _shop(db_session)
    first, second = [await _order(db_session, shop, "sea", "home") for _ in range(2)]
    lot = await _lot(db_session, shop.sea, first.legs[0], second.legs[0])
    assert [
        c.can_deliver for c in await list_consolidations(db_session, shop.admin)
    ] == [False]
    with pytest.raises(AppError) as refused:
        await deliver_consolidation(lot, db_session, shop.admin)
    assert refused.value.code == "shipping.deliver.not_last_leg"
    await db_session.rollback()
    assert await _codes(db_session, first) == ["pending", "pending"]


async def test_a_delivery_lot_delivers_its_orders(db_session: AsyncSession) -> None:
    shop = await _shop(db_session)
    orders = [await _order(db_session, shop, "home") for _ in range(2)]
    lot = await _lot(db_session, shop.home, *(o.legs[0] for o in orders))
    assert [
        c.can_deliver for c in await list_consolidations(db_session, shop.admin)
    ] == [True]
    with pytest.raises(AppError) as refused:
        await advance_consolidation(
            lot, AdvanceConsolidationRequest(), db_session, shop.admin
        )
    assert refused.value.code == "shipping.advance.last_leg"
    await db_session.rollback()

    done = await deliver_consolidation(lot, db_session, shop.admin)
    assert (done.delivered, done.unpaid) == (2, 0)
    for order in orders:
        assert await _status(db_session, order) == ("Delivered", True)
    assert await _lot_code(db_session, lot) == "delivered"


# --- Unpaid orders ----------------------------------------------------------


@pytest.mark.parametrize("status", sorted(AWAITING_MONEY_STATUSES))
async def test_nothing_leaves_before_the_order_is_paid(
    db_session: AsyncSession, status: str
) -> None:
    shop = await _shop(db_session)
    order = await _order(db_session, shop, "sea", "home", status=status)
    lot = await _lot(db_session, shop.sea)

    assert await list_pending_grouping(db_session, shop.admin) == []
    legs = await order_journey(order.id, db_session, shop.admin)
    assert all(leg.order_unpaid and not leg.can_deliver for leg in legs)
    leg = order.legs[0]
    for action in (
        ship_tracking(leg, ShipRequest(), db_session, shop.admin),
        advance_tracking(leg, db_session, shop.admin),
        deliver_tracking(order.legs[1], db_session, shop.admin),
        add_trackings(
            lot, AddTrackingsRequest(tracking_ids=[leg]), db_session, shop.admin
        ),
    ):
        with pytest.raises(AppError) as refused:
            await action
        assert refused.value.code == "shipping.tracking.order_unpaid"
        await db_session.rollback()
    assert await _codes(db_session, order) == ["pending", "pending"]


async def test_a_lot_leaves_without_its_unpaid_orders(
    db_session: AsyncSession,
) -> None:
    shop = await _shop(db_session)
    paid = await _order(db_session, shop, "sea", "home")
    unpaid = await _order(db_session, shop, "sea", "home", status="Pending")
    lot = await _lot(db_session, shop.sea, paid.legs[0], unpaid.legs[0])

    done = await ship_consolidation(lot, ShipRequest(), db_session, shop.admin)
    assert (done.shipped, done.unpaid) == (1, 1)
    assert await _codes(db_session, paid) == ["shipped", "pending"]
    assert await _codes(db_session, unpaid) == ["pending", "pending"]
    row = await db_session.get(
        ShippingRouteTrackingConsolidation, lot, populate_existing=True
    )
    assert row is not None and row.total_orders == 1

    alone = await _lot(db_session, shop.sea, unpaid.legs[0])
    with pytest.raises(AppError) as refused:
        await ship_consolidation(alone, ShipRequest(), db_session, shop.admin)
    assert refused.value.code == "shipping.tracking.order_unpaid"


# --- The order moves, its legs follow ---------------------------------------


async def test_the_legs_follow_the_order(db_session: AsyncSession) -> None:
    """A departure « received » left the import legs « pending »: the parcel
    could then not be delivered without closing them one by one."""
    shop = await _shop(db_session)
    departure_id = (await f.make_departure(db_session)).id
    order = await _order(
        db_session, shop, "sea", "home", grouped_departure_id=departure_id
    )
    lot = await _lot(db_session, shop.sea, order.legs[0])
    for step, expected in (
        ("ordered", ["pending", "pending"]),
        ("in_transit", ["in_progress", "pending"]),
        ("at_customs", ["in_progress", "pending"]),
        ("received", ["completed", "in_progress"]),
        ("distributed", ["completed", "in_progress"]),
    ):
        await propagate_departure_status(
            db_session,
            departure_id=departure_id,
            departure_status=step,
            changed_by_id=shop.admin.id,
        )
        await db_session.commit()
        assert await _codes(db_session, order) == expected, step
    assert await _lot_code(db_session, lot) == "delivered"  # nothing left in it

    await _set(db_session, shop, order, "Delivered")
    assert await _codes(db_session, order) == ["completed", "delivered"]
    # The customer is told once per step, by the order.
    assert await _events(db_session, "tracking.status_changed") == []
    reasons = (await db_session.exec(select(ShippingRouteTrackingLogs))).all()
    assert {log.change_type for log in reasons} == {"order_status"}


async def test_a_delivery_marked_by_mistake_is_to_do_again(
    db_session: AsyncSession,
) -> None:
    shop = await _shop(db_session)
    order = await _order(db_session, shop, "sea", "direct", "home")
    await deliver_tracking(order.legs[1], db_session, shop.admin)
    await _set(db_session, shop, order, "Delivered")
    await _set(db_session, shop, order, "ReadyForPickup")
    # The supplier's parcel was delivered before, and stays so.
    assert await _codes(db_session, order) == ["completed", "delivered", "in_progress"]
    assert await _status(db_session, order) == ("ReadyForPickup", False)
    await deliver_tracking(order.legs[2], db_session, shop.admin)
    assert await _status(db_session, order) == ("Delivered", True)


async def test_a_deposit_order_delivered_at_once_is_asked_its_balance(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The balance was asked at « Received » only, a step a delivery skips."""
    shop = await _shop(db_session)
    order = await _order(
        db_session, shop, "home", status="DepositPaid", payment_plan="deposit"
    )
    ask = AsyncMock(return_value=True)
    monkeypatch.setattr(order_handlers, "request_balance", ask)
    await deliver_tracking(order.legs[0], db_session, shop.admin)
    [event] = await _events(db_session, "order.status_changed")
    await order_handlers.on_order_received_request_balance(db_session, event)
    ask.assert_awaited_once()


@pytest.mark.parametrize("back_to", ["ReadyForPickup", "Backordered"])
async def test_an_undone_delivery_leaves_its_closed_lot(
    db_session: AsyncSession, back_to: str
) -> None:
    """Reopened inside the lot closed with it, the leg was listed nowhere."""
    shop = await _shop(db_session)
    order = await _order(db_session, shop, "home")
    lot = await _lot(db_session, shop.home, order.legs[0])
    await _set(db_session, shop, order, "Delivered")
    assert await _lot_code(db_session, lot) == "delivered"
    await _set(db_session, shop, order, back_to)
    assert await _status(db_session, order) == (back_to, False)
    [row] = await list_pending_grouping(db_session, shop.admin)
    assert (row.tracking_id, row.can_deliver) == (order.legs[0], True)


async def test_a_second_click_on_deliver_sends_no_second_email(
    db_session: AsyncSession,
) -> None:
    shop = await _shop(db_session)
    order = await _order(db_session, shop, "home")
    for _ in range(2):
        await deliver_tracking(order.legs[0], db_session, shop.admin)
    assert len(await _events(db_session, "order.status_changed")) == 1
    assert await _events(db_session, "tracking.status_changed") == []


@pytest.mark.parametrize(
    ("step", "captured"), [("InTransit", 1), ("Delivered", 1), ("", 0)]
)
async def test_a_delivery_captures_the_authorised_card(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, step: str, captured: int
) -> None:
    """Delivered without having been « in transit » (the default capture
    step), the order kept an authorisation that then expired."""
    shop = await _shop(db_session)
    order = await _order(db_session, shop, "home")
    row = await db_session.get(Order, order.id)
    assert row is not None
    await f.make_payment(db_session, row, status="Authorized")
    await db_session.commit()
    monkeypatch.setattr("app.core.runtime_settings.get", AsyncMock(return_value=step))
    capture = AsyncMock()
    monkeypatch.setattr(authorizations, "capture_payment", capture)
    await deliver_tracking(order.legs[0], db_session, shop.admin)
    [event] = await _events(db_session, "order.status_changed")
    await on_order_status_changed_capture_or_void(db_session, event)
    assert capture.await_count == captured


async def test_a_lot_of_arranged_deliveries_can_still_move_on(
    db_session: AsyncSession,
) -> None:
    """Their import leg is the last one: « Deliver » is accepted, and « Next
    leg » still records the arrival at the shop."""
    shop = await _shop(db_session)
    order = await _order(db_session, shop, "sea")
    lot = await _lot(db_session, shop.sea, order.legs[0])
    [row] = await list_consolidations(db_session, shop.admin)
    assert (row.to_customer, row.can_deliver) == (False, True)
    await advance_consolidation(
        lot, AdvanceConsolidationRequest(), db_session, shop.admin
    )
    assert await _codes(db_session, order) == ["completed"]


# --- The supplier's shipping notice -----------------------------------------


async def _notice(s: AsyncSession, order: SimpleNamespace) -> None:
    for code in ("pending", "in_progress"):
        s.add(
            StatusTransition(entity="route_tracking", from_code=code, to_code="shipped")
        )
    await s.commit()
    await on_supplier_order_shipped(
        s, {"local_order_id": str(order.id), "supplier_name": "acme"}
    )


@pytest.mark.parametrize("known_place", [True, False])
async def test_a_supplier_notice_marks_its_own_leg(
    db_session: AsyncSession, known_place: bool
) -> None:
    """The delivery to the customer was marked « shipped » too."""
    shop = await _shop(db_session)
    await f.make_supplier(
        db_session, "acme", origin_place_id=shop.supplier if known_place else None
    )
    order = await _order(db_session, shop, "sea", "home")
    await _notice(db_session, order)
    assert await _codes(db_session, order) == ["shipped", "pending"]


async def test_a_supplier_notice_reaches_a_direct_parcel(
    db_session: AsyncSession,
) -> None:
    """Sent straight to the customer on the mode they chose: that leg leaves
    the warehouse on paper, the order line tells it is the supplier's."""
    shop = await _shop(db_session)
    await f.make_supplier(db_session, "acme", origin_place_id=shop.supplier)
    order = await _order(db_session, shop, "home")
    await _notice(db_session, order)
    assert await _codes(db_session, order) == ["pending"]  # nothing tells

    row = await db_session.get(Order, order.id)
    assert row is not None
    product = await f.make_product(db_session)
    line = await f.make_order_line(db_session, row, product)
    line.notes = "fulfillment_segments=supplier_direct:1"
    db_session.add(line)
    await db_session.commit()
    await on_supplier_order_shipped(
        db_session, {"local_order_id": str(order.id), "supplier_name": "acme"}
    )
    assert await _codes(db_session, order) == ["shipped"]


# --- What the customer reads ------------------------------------------------


async def test_the_customer_reads_no_working_text(db_session: AsyncSession) -> None:
    shop = await _shop(db_session)
    order = await _order(db_session, shop, "sea", "home")
    await _lot(db_session, shop.sea, order.legs[0])
    leg = await db_session.get(ShippingRouteTracking, order.legs[1])
    assert leg is not None
    leg.notes = "Tronçon activé dans la séquence"  # written by earlier versions
    db_session.add(leg)
    await db_session.commit()
    await advance_tracking(order.legs[0], db_session, shop.admin)

    seen = (await _tracking_for(db_session, order.id)).model_dump_json()
    for text in ("Internal name", "CONS-", "séquence", "sequence and", "Leg "):
        assert text not in seen
    first = await db_session.get(
        ShippingRouteTracking, order.legs[0], populate_existing=True
    )
    assert first is not None and first.notes is None
