"""Integration (real DB): service articles (installation, configuration…),
lot D of the brand and quote chantier (owner decision of 01/12/2026).

A service is sold like an article but ships nothing: no stock reserved, no
weight nor value in the freight, no customs, no grouped departure, no
supplier purchase; it goes through a quote like any article, can be a
component of a configuration (« installed ») bought whole, and appears on
the order like any line."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Request, Response
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import cart as cart_routes
from app.api.routes import packs as pack_routes
from app.api.routes import quote_direct
from app.api.routes.admin_product import admin_update_product
from app.api.routes.admin_quote_requests import issue_quote_request
from app.api.routes.cart import checkout_my_cart, replace_my_cart_items
from app.api.routes.quote_direct import (
    DirectQuoteItem,
    DirectQuoteRequestSubmit,
    create_direct_quote_request,
)
from app.core.config import settings
from app.features.cart.models.cart import CartReplaceRequest, CheckoutRequest
from app.features.cart.models.quote_request import QuoteContext
from app.features.cart.services.quote import QuoteDelivery, QuoteIssueBody, QuoteLine
from app.features.departure.models import GroupedDeparture
from app.features.departure.reception import dashboard
from app.features.integrations.services.supplier_order_service import (
    lines_by_supplier,
)
from app.features.inventory.models.inventory import Inventory
from app.features.inventory.models.stock_movement import InventoryStockMovement
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.order.models.order_status import OrderStatus
from app.features.place.models import Place
from app.features.product.models.product import (
    AvailabilityMode,
    PricingMode,
    Product,
    ProductUpdate,
)
from app.features.product.services.pack_update import PackItemWrite, PackWrite
from app.features.product.services.publication import publication_blockers
from app.features.shipping.models.route import ShippingRoute
from app.features.user.models.user import User

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "support@example.pf")

    async def _deliver(**_: Any) -> bool:
        return True

    async def _nothing(*_args: Any, **_kwargs: Any) -> dict[Any, Any]:
        return {}

    monkeypatch.setattr(quote_direct, "send_quote_support_email", _deliver)
    monkeypatch.setattr(
        "app.features.order.services.checkout.refresh_supplier_availability", _nothing
    )


async def _seed(session: AsyncSession) -> SimpleNamespace:
    tag = uuid.uuid4().hex[:6]
    warehouse = Place(
        name=f"Entrepôt {tag}", type="warehouse", is_warehouse=True, country="FR"
    )
    customer = Place(name=f"Client {tag}", type="address")
    session.add_all([warehouse, customer])
    await session.flush()
    nas = Product(
        name=f"NAS 4 baies {tag}",
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal("10000"),
        weight=2.0,
        is_supplier_managed=False,
        supplier_name="shop",
        supplier_sku=f"nas-{tag}",
    )
    # Typed as a physical article on purpose: the service flag wins.
    install = Product(
        name=f"Installation sur site {tag}",
        base_price=Decimal("50000"),
        is_service=True,
        pricing_mode=PricingMode.IMPORT,
        availability_mode=AvailabilityMode.STOCK,
        weight=5.0,
        dimensions_length=1.0,
        is_supplier_managed=False,
        supplier_name="shop",
        supplier_sku=f"inst-{tag}",
    )
    buyer = User(
        email=f"buyer+{tag}@test.local",
        is_active=True,
        is_verified=True,
        hashed_password="x",
    )
    admin = User(
        email=f"admin+{tag}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    session.add_all([nas, install, buyer, admin])
    await session.flush()
    session.add(
        Inventory(
            product_id=nas.id, quantity=Decimal("10.00"), compute_from_movements=False
        )
    )
    # 500 per parcel + 1000 per kg; free from 40 000 of goods. Counting the
    # service would weigh 5 kg more, or make the parcel free.
    session.add(
        ShippingRoute(
            from_place_id=warehouse.id,
            to_place_id=customer.id,
            name=f"Livraison {tag}",
            mode="road",
            is_to_customer=True,
            last_leg_delivery_type=f"home_{tag}",
            base_price=Decimal("500"),
            price_per_kg=Decimal("1000"),
            free_shipping_threshold=Decimal("40000"),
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
        nas=nas.id,
        install=install.id,
        buyer=buyer.id,
        delivery_type=f"home_{tag}",
        admin=cast(
            User, SimpleNamespace(id=admin.id, email=admin.email, full_name="Admin")
        ),
    )
    await session.commit()
    return seed


async def _buyer(session: AsyncSession, seed: SimpleNamespace) -> User:
    user = await session.get(User, seed.buyer)
    assert user is not None
    return user


async def _stand_in(session: AsyncSession, seed: SimpleNamespace) -> User:
    """A detached copy: the routes commit, which expires an ORM user."""
    buyer = await _buyer(session, seed)
    return cast(
        User,
        SimpleNamespace(
            id=buyer.id,
            email=buyer.email,
            full_name=None,
            phone=None,
            price_group_id=None,
            is_superuser=False,
        ),
    )


async def _fill_cart(
    session: AsyncSession, seed: SimpleNamespace, items: list[tuple[uuid.UUID, int]]
) -> None:
    await replace_my_cart_items(
        session,
        await _buyer(session, seed),
        CartReplaceRequest.model_validate(
            {"items": [{"product_id": str(pid), "quantity": qty} for pid, qty in items]}
        ),
    )


async def _checkout(
    session: AsyncSession, seed: SimpleNamespace, **fields: Any
) -> Order:
    response = await checkout_my_cart(
        session,
        await _buyer(session, seed),
        CheckoutRequest(
            shipping_address="1 rue du Test, Papeete",
            cgv_accepted=True,
            delivery_type=seed.delivery_type,
            **fields,
        ),
    )
    order = await session.get(Order, response.order_id)
    assert order is not None
    return order


async def _lines(session: AsyncSession, order_id: uuid.UUID) -> list[OrderLine]:
    return list(
        (
            await session.exec(
                select(OrderLine).where(col(OrderLine.order_id) == order_id)
            )
        ).all()
    )


async def _movements(session: AsyncSession, order_id: uuid.UUID) -> list[Any]:
    return list(
        (
            await session.exec(
                select(InventoryStockMovement).where(
                    col(InventoryStockMovement.reference_id) == order_id
                )
            )
        ).all()
    )


async def test_a_service_ships_nothing_whatever_was_typed(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    install = await db_session.get(Product, seed.install)
    assert install is not None
    assert install.pricing_mode == PricingMode.FIXED
    assert install.availability_mode == AvailabilityMode.CONTINUOUS
    assert install.weight is None and install.dimensions_length is None
    # Publishable with its typed price alone: no weight nor customs rate.
    assert await publication_blockers(db_session, install) == []


async def test_freight_is_computed_on_the_physical_article_only(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    # The article comes from the supplier (no local stock): it travels with
    # the departure and is bought (local units would be neither).
    nas = await db_session.get(Product, seed.nas)
    assert nas is not None
    nas.supplier_quantity = Decimal("5")
    stock = (
        await db_session.exec(select(Inventory).where(Inventory.product_id == seed.nas))
    ).one()
    stock.quantity = Decimal("0")
    db_session.add_all([nas, stock])
    await db_session.commit()
    await _fill_cart(db_session, seed, [(seed.nas, 1), (seed.install, 1)])
    order = await _checkout(db_session, seed)

    # 500 + 2 kg × 1000: the service neither weighs nor reaches the franco.
    assert order.shipping_fee_amount == Decimal("2500.00")
    assert order.subtotal_amount == Decimal("60000.00")
    assert order.total_amount == Decimal("62500.00")

    lines = {ln.product_id: ln for ln in await _lines(db_session, order.id)}
    assert set(lines) == {seed.nas, seed.install}
    service = lines[seed.install]
    assert (service.quantity, service.unit_price) == (1, Decimal("50000.00"))
    assert service.import_service_level is None
    assert service.notes is None  # no fulfilment segment

    # The article travels with the open departure.
    assert order.grouped_departure_id is not None
    # Stock moves for the article only.
    moved = {m.product_id for m in await _movements(db_session, order.id)}
    assert moved == {seed.nas}
    # The supplier purchase order leaves the service out.
    purchase = await lines_by_supplier(db_session, order.id)
    assert [line.supplier_sku for line in purchase.get("shop", [])] == [
        f"nas-{seed.tag}"
    ]


async def test_an_order_of_services_only_pays_no_delivery(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    await _fill_cart(db_session, seed, [(seed.install, 2)])
    order = await _checkout(db_session, seed)

    assert order.shipping_fee_amount == Decimal("0.00")
    assert order.total_amount == Decimal("100000.00")
    assert order.grouped_departure_id is None
    assert await _movements(db_session, order.id) == []


async def test_a_quote_with_a_service_is_ordered(db_session: AsyncSession) -> None:
    seed = await _seed(db_session)
    response = await create_direct_quote_request(
        DirectQuoteRequestSubmit(
            context_type=QuoteContext.PRODUCT,
            context_id=seed.nas,
            items=[
                DirectQuoteItem(product_id=seed.nas, quantity=1),
                DirectQuoteItem(product_id=seed.install, quantity=1),
            ],
            notes="Installé dans notre local technique.",
        ),
        cast(
            Request,
            SimpleNamespace(headers={}, client=SimpleNamespace(host="10.0.0.8")),
        ),
        db_session,
        await _stand_in(db_session, seed),
    )
    quote_id = response.quote_request_id
    await issue_quote_request(
        quote_id,
        QuoteIssueBody(
            lines=[
                QuoteLine(
                    product_id=seed.nas,
                    product_name="NAS 4 baies",
                    quantity=1,
                    unit_price=Decimal("9500"),
                ),
                QuoteLine(
                    product_id=seed.install,
                    product_name="Installation sur site",
                    quantity=1,
                    unit_price=Decimal("45000"),
                ),
            ],
            shipping_fee_amount=Decimal("1500"),
            delivery=QuoteDelivery(delivery_type=seed.delivery_type),
            send_email=False,
        ),
        db_session,
        seed.admin,
    )
    await cart_routes.accept_my_quote(
        quote_id, db_session, await _stand_in(db_session, seed)
    )
    order = await _checkout(db_session, seed, quote_request_id=quote_id)

    assert order.shipping_fee_amount == Decimal("1500.00")
    assert order.total_amount == Decimal("56000.00")
    lines = sorted(
        (ln.product_id, ln.quantity, ln.unit_price)
        for ln in await _lines(db_session, order.id)
    )
    assert lines == sorted(
        [
            (seed.nas, 1, Decimal("9500.00")),
            (seed.install, 1, Decimal("45000.00")),
        ]
    )
    moved = {m.product_id for m in await _movements(db_session, order.id)}
    assert moved == {seed.nas}


class _PackRequest:
    headers: dict[str, str] = {}
    client = SimpleNamespace(host="10.0.0.9")

    class url:  # noqa: N801 - mimics starlette's request.url
        scheme = "http"
        netloc = "test"


async def test_an_installed_configuration_is_bought_online(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    created = await pack_routes.admin_create_pack(
        PackWrite(
            name=f"NAS installé {seed.tag}",
            is_published=True,
            discount_pct=Decimal("10"),
            items=[
                PackItemWrite(product_id=seed.nas, quantity=1),
                PackItemWrite(product_id=seed.install, quantity=1),
            ],
        ),
        _PackRequest(),  # type: ignore[arg-type]
        db_session,
        cast(Any, None),
    )
    # The service blocks nothing: the configuration is bought directly.
    assert created.blocked_count == 0
    assert [item.issue for item in created.items] == [None, None]

    page = await pack_routes.get_pack_page(
        created.slug,
        _PackRequest(),  # type: ignore[arg-type]
        Response(),
        db_session,
        None,
    )
    assert page.available is True and page.on_quote is False
    assert page.price_from == Decimal("60000")

    await _fill_cart(db_session, seed, [(seed.nas, 1), (seed.install, 1)])
    order = await _checkout(db_session, seed)

    # 10 % off both components; the freight still weighs the NAS alone.
    assert order.pack_discount_amount == Decimal("6000.00")
    assert order.shipping_fee_amount == Decimal("2500.00")
    assert order.subtotal_amount == Decimal("60000.00")
    assert {ln.product_id for ln in await _lines(db_session, order.id)} == {
        seed.nas,
        seed.install,
    }
    moved = {m.product_id for m in await _movements(db_session, order.id)}
    assert moved == {seed.nas}


async def test_the_departure_margin_counts_the_service_cost_with_its_revenue(
    db_session: AsyncSession,
) -> None:
    """A mixed order on a departure: its whole amount is revenue, so the
    service's cost counts too (the service ships nothing: no unit)."""
    seed = await _seed(db_session)
    paid = OrderStatus(name="Paid")
    departure = GroupedDeparture(
        name=f"Marge {seed.tag}",
        order_cutoff_at=datetime.now(UTC) + timedelta(days=10),
        status="received",
    )
    db_session.add_all([paid, departure])
    await db_session.flush()
    order = Order(
        user_id=seed.buyer,
        order_status_id=paid.id,
        order_number=f"CMD-{uuid.uuid4().hex[:6]}",
        total_amount=Decimal("60000"),
        grouped_departure_id=departure.id,
    )
    db_session.add(order)
    await db_session.flush()
    db_session.add_all(
        [
            OrderLine(
                order_id=order.id,
                product_id=seed.nas,
                quantity=1,
                unit_price=Decimal("10000"),
                cost_amount_snapshot=Decimal("7000"),
            ),
            OrderLine(
                order_id=order.id,
                product_id=seed.install,
                quantity=1,
                unit_price=Decimal("50000"),
                cost_amount_snapshot=Decimal("6000"),
            ),
        ]
    )
    await db_session.commit()
    await db_session.refresh(departure)

    board = await dashboard(db_session, departure)
    assert board.revenue == Decimal("60000")
    assert board.goods_cost_estimated == Decimal("13000.00")
    assert board.gross_margin == Decimal("47000.00")
    assert board.units == 1


async def test_a_parent_turned_into_a_service_turns_its_variants_too(
    db_session: AsyncSession,
) -> None:
    """The variants are the rows sold: the parent's flag reaches them, and
    they are normalised (fixed price, always orderable, no weight)."""
    seed = await _seed(db_session)
    admin = User(
        email=f"admin2+{seed.tag}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    parent = Product(
        name=f"Installation {seed.tag}",
        base_price=Decimal("20000"),
        pricing_mode=PricingMode.FIXED,
        has_variants=True,
        is_supplier_managed=False,
    )
    db_session.add_all([admin, parent])
    await db_session.flush()
    variants = [
        Product(
            name=f"Installation {seed.tag} — {label}",
            base_price=Decimal(price),
            pricing_mode=PricingMode.FIXED,
            availability_mode=AvailabilityMode.STOCK,
            weight=1.5,
            parent_product_id=parent.id,
            variant_options={"Postes": label},
            is_supplier_managed=False,
        )
        for label, price in (("1 poste", "20000"), ("5 postes", "80000"))
    ]
    db_session.add_all(variants)
    await db_session.flush()
    parent_id, variant_ids = parent.id, [v.id for v in variants]
    await db_session.commit()
    await db_session.refresh(admin)

    await admin_update_product(
        session=db_session,
        current_user=admin,
        product_id=parent_id,
        payload=ProductUpdate(is_service=True),
    )
    db_session.expire_all()
    for variant_id in variant_ids:
        variant = await db_session.get(Product, variant_id)
        assert variant is not None
        assert variant.is_service is True
        assert variant.weight is None
        assert variant.availability_mode == AvailabilityMode.CONTINUOUS

    await db_session.refresh(admin)
    await admin_update_product(
        session=db_session,
        current_user=admin,
        product_id=parent_id,
        payload=ProductUpdate(is_service=False),
    )
    db_session.expire_all()
    for variant_id in variant_ids:
        variant = await db_session.get(Product, variant_id)
        assert variant is not None and variant.is_service is False
