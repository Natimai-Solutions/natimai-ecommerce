"""Integration (real DB): units served from local stock are not bought again.

The checkout serves a line from the shop's own stock first and records the
split on the line (``fulfillment_segments=local:N,…``); ``quantity`` stays
the full quantity. The supplier purchase order, the grouped departure
(shortages, minimum of units, goods receipt, the purchase order per SKU) and the attachment of the order
to a departure count only the units the supplier provides.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import cart as cart_routes
from app.api.routes.admin_orders import _sku_summary_rows
from app.api.routes.cart import checkout_my_cart, replace_my_cart_items
from app.features.cart.models.cart import CartReplaceRequest, CheckoutRequest
from app.features.departure import services as departure_services
from app.features.departure.models import GroupedDeparture
from app.features.departure.reception import reconcile
from app.features.departure.services import close_departure, find_shortages
from app.features.integrations.services.supplier_order_service import (
    lines_by_supplier,
)
from app.features.inventory.models.inventory import Inventory
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.order.models.order_status import OrderStatus
from app.features.order.services.fulfillment import (
    FulfillmentAllocation,
    FulfillmentSegment,
    format_fulfillment_segments_note,
)
from app.features.place.models import Place
from app.features.product.models.product import PricingMode, Product
from app.features.shipping.models.route import ShippingRoute
from app.features.user.models.user import User

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _nothing(*_args: Any, **_kwargs: Any) -> dict[Any, Any]:
        return {}

    monkeypatch.setattr(cart_routes, "refresh_supplier_availability", _nothing)


# --- Through the real checkout ----------------------------------------------


async def _seed_shop(
    session: AsyncSession, *, local: str, supplier: str
) -> SimpleNamespace:
    tag = uuid.uuid4().hex[:6]
    warehouse = Place(
        name=f"Entrepôt {tag}", type="warehouse", is_warehouse=True, country="PF"
    )
    customer = Place(name=f"Client {tag}", type="address")
    session.add_all([warehouse, customer])
    await session.flush()
    product = Product(
        name=f"Écran {tag}",
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal("10000"),
        weight=2.0,
        is_supplier_managed=False,
        supplier_name="alpha",
        supplier_sku=f"scr-{tag}",
        supplier_quantity=Decimal(supplier),
    )
    buyer = User(
        email=f"buyer+{tag}@test.local",
        is_active=True,
        is_verified=True,
        hashed_password="x",
    )
    session.add_all([product, buyer])
    await session.flush()
    session.add(
        Inventory(
            product_id=product.id,
            quantity=Decimal(local),
            compute_from_movements=False,
        )
    )
    session.add(
        ShippingRoute(
            from_place_id=warehouse.id,
            to_place_id=customer.id,
            name=f"Livraison {tag}",
            mode="road",
            is_to_customer=True,
            last_leg_delivery_type=f"home_{tag}",
            base_price=Decimal("500"),
            price_per_kg=Decimal("0"),
            eta_days=2,
        )
    )
    session.add(
        GroupedDeparture(
            name=f"Départ {tag}",
            order_cutoff_at=datetime.now(UTC) + timedelta(days=10),
            status="open",
            is_published=True,
        )
    )
    seed = SimpleNamespace(
        tag=tag,
        product=product.id,
        sku=product.supplier_sku,
        buyer=buyer.id,
        delivery_type=f"home_{tag}",
    )
    await session.commit()
    return seed


async def _order_via_checkout(
    session: AsyncSession, seed: SimpleNamespace, quantity: int
) -> tuple[Order, OrderLine]:
    buyer = await session.get(User, seed.buyer)
    assert buyer is not None
    await replace_my_cart_items(
        session,
        buyer,
        CartReplaceRequest.model_validate(
            {"items": [{"product_id": str(seed.product), "quantity": quantity}]}
        ),
    )
    buyer = await session.get(User, seed.buyer)
    assert buyer is not None
    response = await checkout_my_cart(
        session,
        buyer,
        CheckoutRequest(
            shipping_address="1 rue du Test, Papeete",
            cgv_accepted=True,
            delivery_type=seed.delivery_type,
        ),
    )
    order = await session.get(Order, response.order_id)
    assert order is not None
    (line,) = (
        await session.exec(select(OrderLine).where(col(OrderLine.order_id) == order.id))
    ).all()
    return order, line


async def test_fully_local_order_buys_nothing_and_joins_no_departure(
    db_session: AsyncSession,
) -> None:
    seed = await _seed_shop(db_session, local="10", supplier="10")
    order, line = await _order_via_checkout(db_session, seed, 3)

    assert line.quantity == 3
    assert line.notes == "fulfillment_segments=local:3"
    # Nothing to buy: no purchase-order line, so no purchase order.
    assert await lines_by_supplier(db_session, order.id) == {}
    # Nothing travels: the order is attached to no grouped departure.
    assert order.grouped_departure_id is None


async def test_split_line_orders_the_remainder_only(db_session: AsyncSession) -> None:
    seed = await _seed_shop(db_session, local="2", supplier="10")
    order, line = await _order_via_checkout(db_session, seed, 5)

    assert line.quantity == 5
    assert line.notes == "fulfillment_segments=local:2,consolidation_pf:3"
    purchase = await lines_by_supplier(db_session, order.id)
    assert [(po.supplier_sku, po.quantity) for po in purchase["alpha"]] == [
        (seed.sku, 3)
    ]
    # Supplier goods travel: the order follows the open departure.
    assert order.grouped_departure_id is not None


async def test_supplier_only_line_orders_everything(db_session: AsyncSession) -> None:
    seed = await _seed_shop(db_session, local="0", supplier="10")
    order, _line = await _order_via_checkout(db_session, seed, 4)

    purchase = await lines_by_supplier(db_session, order.id)
    assert [po.quantity for po in purchase["alpha"]] == [4]
    assert order.grouped_departure_id is not None


# --- Orders written directly (legacy lines, departures) ----------------------


def _note(local: int, supplier: int) -> str | None:
    segments = []
    if local:
        segments.append(FulfillmentAllocation(FulfillmentSegment.LOCAL, Decimal(local)))
    if supplier:
        segments.append(
            FulfillmentAllocation(
                FulfillmentSegment.VIA_MAIN_WAREHOUSE, Decimal(supplier)
            )
        )
    return format_fulfillment_segments_note(segments)


async def _seed_departure(
    session: AsyncSession,
    lines: list[tuple[int, str | None]],
    *,
    min_units: int | None = None,
) -> SimpleNamespace:
    """One paid order per line on a departure, all of the same product."""
    tag = uuid.uuid4().hex[:6]
    departure = GroupedDeparture(
        name=f"Départ {tag}",
        order_cutoff_at=datetime.now(UTC) + timedelta(days=1),
        status="open",
        min_units=min_units,
    )
    product = Product(
        name=f"Portable {tag}",
        supplier_name="alpha",
        supplier_sku=f"pc-{tag}",
        supplier_price=Decimal("10"),
    )
    paid = (
        await session.exec(select(OrderStatus).where(OrderStatus.name == "Paid"))
    ).first() or OrderStatus(name="Paid")
    buyer = User(email=f"b+{tag}@test.local", hashed_password="x")
    session.add_all([departure, product, paid, buyer])
    await session.flush()
    order_ids = []
    for index, (quantity, notes) in enumerate(lines):
        order = Order(
            user_id=buyer.id,
            order_status_id=paid.id,
            order_number=f"CMD-{tag}-{index}",
            total_amount=Decimal("100"),
            grouped_departure_id=departure.id,
            created_at=datetime.now(UTC) + timedelta(seconds=index),
        )
        session.add(order)
        await session.flush()
        session.add(
            OrderLine(
                order_id=order.id,
                product_id=product.id,
                quantity=quantity,
                unit_price=Decimal(20),
                notes=notes,
            )
        )
        order_ids.append(order.id)
    seed = SimpleNamespace(
        departure=departure.id,
        product=product.id,
        sku=product.supplier_sku,
        orders=order_ids,
    )
    await session.commit()
    return seed


async def test_legacy_line_without_split_orders_the_full_quantity(
    db_session: AsyncSession,
) -> None:
    seed = await _seed_departure(db_session, [(4, None), (2, "a free note")])

    for order_id, expected in zip(seed.orders, (4, 2), strict=True):
        purchase = await lines_by_supplier(db_session, order_id)
        assert [po.quantity for po in purchase["alpha"]] == [expected]


async def test_departure_shortages_ignore_local_units(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 5 + 4 units bought, of which 4 + 1 came from local stock: 4 to order.
    seed = await _seed_departure(db_session, [(5, _note(4, 1)), (4, _note(1, 3))])
    live = {seed.sku: Decimal("4")}

    async def _live(*_args: Any, **_kwargs: Any) -> dict[str, Decimal]:
        return live

    monkeypatch.setattr(departure_services, "refresh_supplier_availability", _live)
    orders = list(
        (
            await db_session.exec(select(Order).where(col(Order.id).in_(seed.orders)))
        ).all()
    )
    # The supplier's 4 cover the 4 it must provide (9 counting local units).
    assert await find_shortages(db_session, orders) == []

    live[seed.sku] = Decimal("3")
    (shortage,) = await find_shortages(db_session, orders)
    assert (shortage.ordered_quantity, shortage.available_quantity) == (4, 3)


async def test_fully_local_lines_raise_no_shortage(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed_departure(db_session, [(3, _note(3, 0))])

    async def _live(*_args: Any, **_kwargs: Any) -> dict[str, Decimal]:
        return {seed.sku: Decimal("0")}

    monkeypatch.setattr(departure_services, "refresh_supplier_availability", _live)
    orders = list(
        (
            await db_session.exec(select(Order).where(col(Order.id).in_(seed.orders)))
        ).all()
    )
    assert await find_shortages(db_session, orders) == []


async def test_departure_minimum_counts_supplier_units_only(
    db_session: AsyncSession,
) -> None:
    # 10 units sold, only 4 travel: a minimum of 5 is not reached.
    seed = await _seed_departure(
        db_session, [(6, _note(6, 0)), (4, _note(2, 2)), (2, None)], min_units=5
    )
    departure = await db_session.get(GroupedDeparture, seed.departure)
    assert departure is not None
    result = await close_departure(db_session, departure=departure, check_stock=False)
    assert result.threshold_reached is False
    assert result.closed is False

    departure.min_units = 4
    result = await close_departure(db_session, departure=departure, check_stock=False)
    assert result.threshold_reached is True


async def test_reception_expects_supplier_units_only(
    db_session: AsyncSession,
) -> None:
    seed = await _seed_departure(
        db_session, [(6, _note(6, 0)), (4, _note(1, 3)), (2, None)]
    )
    departure = await db_session.get(GroupedDeparture, seed.departure)
    assert departure is not None

    report = await reconcile(db_session, departure)

    (line,) = report.lines
    assert line.expected_quantity == 3 + 2
    assert report.expected_units == 5
    # The fully local order has nothing to receive.
    assert {rec.order_id for rec in report.orders} == set(seed.orders[1:])
    by_order = {rec.order_id: rec for rec in report.orders}
    assert [ln.quantity for ln in by_order[seed.orders[1]].lines] == [3]
    assert [ln.quantity for ln in by_order[seed.orders[2]].lines] == [2]


async def _departure_sku_summary(
    session: AsyncSession, departure_id: uuid.UUID
) -> list[Any]:
    return await _sku_summary_rows(
        session,
        departure_id=departure_id,
        unassigned=False,
        status=None,
        date_from=None,
        date_to=None,
    )


async def test_departure_purchase_order_per_sku_orders_supplier_units_only(
    db_session: AsyncSession,
) -> None:
    # 13 units sold: 6 + 2 from local stock, 3 + 2 (legacy line) to order.
    seed = await _seed_departure(
        db_session, [(6, _note(6, 0)), (5, _note(2, 3)), (2, None)]
    )

    (row,) = await _departure_sku_summary(db_session, seed.departure)

    assert row.product_id == seed.product
    assert row.quantity == 5
    # The fully local order buys nothing of this product.
    assert row.orders_count == 2


async def test_departure_purchase_order_per_sku_skips_fully_local_products(
    db_session: AsyncSession,
) -> None:
    seed = await _seed_departure(db_session, [(3, _note(3, 0)), (2, _note(2, 0))])

    assert await _departure_sku_summary(db_session, seed.departure) == []
