"""Integration (real DB): an article gone on quote while in a cart (lot C of
the brand and quote chantier, review of 01/12/2026) — the cart mirror keeps
the line, marked and unpriced, the checkout refuses it, a quote request from
the cart takes it; an article on quote needs no computable price to be
published (decision of 01/12/2026), shows none when it has none, and an
accepted quote holding one without weight goes all the way to an order."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Request
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import cart as cart_routes
from app.api.routes import quote_direct
from app.api.routes.admin_quote_requests import (
    get_quote_request,
    issue_quote_request,
)
from app.api.routes.cart import (
    checkout_my_cart,
    create_quote_request,
    get_my_cart,
    replace_my_cart_items,
)
from app.api.routes.product_catalog import get_product_shipping_modes
from app.api.routes.quote_direct import (
    DirectQuoteItem,
    DirectQuoteRequestSubmit,
    create_direct_quote_request,
)
from app.core.config import settings
from app.core.errors import AppError
from app.features.cart.models.cart import CartReplaceRequest, CheckoutRequest
from app.features.cart.models.quote_request import (
    QuoteContext,
    QuoteRequest,
    QuoteRequestSubmit,
)
from app.features.cart.services.quote import QuoteIssueBody, QuoteLine
from app.features.inventory.models.inventory import Inventory
from app.features.inventory.services.availability import publish_with_availability
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.place.models import Place
from app.features.product.crud.product import crud_product
from app.features.product.models.product import (
    PricingMode,
    Product,
    QuotePriceHint,
    SaleMode,
)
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

    monkeypatch.setattr(quote_direct, "_send_quote_support_email", _deliver)
    monkeypatch.setattr(cart_routes, "_send_quote_support_email", _deliver)
    monkeypatch.setattr(
        "app.features.order.services.checkout.refresh_supplier_availability", _nothing
    )


def _request() -> Request:
    return cast(
        Request, SimpleNamespace(headers={}, client=SimpleNamespace(host="10.0.0.4"))
    )


def _product(name: str, **fields: Any) -> Product:
    values: dict[str, Any] = {
        "pricing_mode": PricingMode.FIXED,
        "base_price": Decimal("45000"),
        "is_supplier_managed": False,
        "supplier_name": "shop",
        "supplier_sku": f"s-{uuid.uuid4().hex[:6]}",
    }
    return Product(name=name, **{**values, **fields})


async def _seed(session: AsyncSession) -> SimpleNamespace:
    plain = _product("Disque 8 To", base_price=Decimal("32000"))
    # Put in the cart, then switched to quote by the admin.
    switch = _product(
        "Switch 48 ports",
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.FROM,
    )
    # On quote, never priced: imported, no weight and no customs rate.
    rack = _product(
        "Baie en allocation",
        pricing_mode=PricingMode.IMPORT,
        base_price=None,
        cost_amount=Decimal("250000"),
        cost_currency=settings.REFERENCE_CURRENCY,
        weight=None,
        customs_rate_pct=None,
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.NONE,
    )
    # On quote « from », but no price to show: a fixed price never typed.
    router = _product(
        "Routeur cœur de réseau",
        base_price=Decimal("0"),
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.FROM,
    )
    # On quote, its cost in a currency with no rate: no price either.
    foreign = _product(
        "Serveur importé",
        pricing_mode=PricingMode.IMPORT,
        base_price=None,
        cost_amount=Decimal("9000"),
        cost_currency="ZZZ",
        weight=Decimal("30"),
        customs_rate_pct=Decimal("5"),
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.NONE,
    )
    # Sold directly, no weight: still not published.
    loose = _product(
        "Câble sans poids",
        pricing_mode=PricingMode.IMPORT,
        base_price=None,
        cost_amount=Decimal("1000"),
        cost_currency=settings.REFERENCE_CURRENCY,
        weight=None,
        customs_rate_pct=Decimal("5"),
    )
    buyer = User(
        email=f"buyer+{uuid.uuid4().hex[:8]}@test.local",
        is_active=True,
        is_verified=True,
        hashed_password="x",
    )
    admin = User(
        email=f"admin+{uuid.uuid4().hex[:8]}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    session.add_all([plain, switch, rack, router, foreign, loose, buyer, admin])
    await session.flush()
    for product in (plain, switch, rack):
        session.add(
            Inventory(
                product_id=product.id,
                quantity=Decimal("10.00"),
                compute_from_movements=False,
            )
        )
    seed = SimpleNamespace(
        plain=plain.id,
        switch=switch.id,
        rack=rack.id,
        router=router.id,
        foreign=foreign.id,
        loose=loose.id,
        buyer=buyer.id,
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


def _cart(*lines: tuple[uuid.UUID, int]) -> CartReplaceRequest:
    return CartReplaceRequest.model_validate(
        {"items": [{"product_id": str(pid), "quantity": qty} for pid, qty in lines]}
    )


async def test_the_mirror_keeps_a_line_gone_on_quote_and_the_checkout_refuses_it(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    cart = await replace_my_cart_items(
        db_session,
        await _buyer(db_session, seed),
        _cart((seed.plain, 1), (seed.switch, 2)),
    )
    lines = {i.product_id: i for i in cart.items}
    assert lines[seed.plain].unavailable_code is None
    assert lines[seed.plain].unit_price == Decimal("32000")
    # Kept, marked, at no price: the cart cannot order it.
    assert lines[seed.switch].unavailable_code == "cart.item.quote_only"
    assert lines[seed.switch].unit_price == Decimal("0")
    assert cart.total_amount == Decimal("32000")
    # The server cart read back says the same.
    again = await get_my_cart(db_session, await _buyer(db_session, seed))
    assert {i.product_id: i.unavailable_code for i in again.items} == {
        seed.plain: None,
        seed.switch: "cart.item.quote_only",
    }

    with pytest.raises(AppError) as refused:
        await checkout_my_cart(
            db_session,
            await _buyer(db_session, seed),
            CheckoutRequest(
                shipping_address="1 rue du Test, Papeete", cgv_accepted=True
            ),
        )
    assert refused.value.code == "cart.item.quote_only"
    assert refused.value.details == {"product_id": str(seed.switch)}
    assert (await db_session.exec(select(Order))).first() is None


async def test_a_quote_is_requested_from_a_cart_holding_an_article_on_quote(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    # The dialog mirrors the cart first, then asks the quote from it.
    await replace_my_cart_items(
        db_session,
        await _buyer(db_session, seed),
        _cart((seed.plain, 1), (seed.switch, 2), (seed.rack, 1)),
    )
    response = await create_quote_request(
        db_session,
        await _buyer(db_session, seed),
        QuoteRequestSubmit(notes="Pour la salle serveur."),
    )
    quote = await db_session.get(QuoteRequest, response.quote_request_id)
    assert quote is not None
    items = {
        uuid.UUID(str(line["product_id"])): line
        for line in (quote.items_snapshot or {})["items"]
    }
    assert set(items) == {seed.plain, seed.switch, seed.rack}
    # The server prices the lines on quote: « from » at its price, the one
    # that has none at 0 — the quote sets it.
    assert Decimal(items[seed.switch]["unit_price"]) == Decimal("45000")
    assert Decimal(items[seed.rack]["unit_price"]) == Decimal("0")
    assert Decimal(items[seed.plain]["unit_price"]) == Decimal("32000")
    assert Decimal((quote.items_snapshot or {})["subtotal_amount"]) == Decimal("122000")

    # The back office is told what the rack lacks for its delivery.
    detail = await get_quote_request(response.quote_request_id, db_session, seed.admin)
    warnings = {
        line.product_id: line.logistics_warnings for line in detail.proposed_lines
    }
    assert warnings[seed.plain] == []
    assert warnings[seed.switch] == []
    assert sorted(warnings[seed.rack]) == ["customs_rate_unresolved", "weight_missing"]


async def test_an_accepted_quote_with_an_unweighed_article_on_quote_is_ordered(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    response = await create_direct_quote_request(
        DirectQuoteRequestSubmit(
            context_type=QuoteContext.PRODUCT,
            context_id=seed.rack,
            items=[DirectQuoteItem(product_id=seed.rack, quantity=2)],
            notes="Livraison à Papeete.",
        ),
        _request(),
        db_session,
        await _buyer(db_session, seed),
    )
    quote_id = response.quote_request_id
    await issue_quote_request(
        quote_id,
        QuoteIssueBody(
            lines=[
                QuoteLine(
                    product_id=seed.rack,
                    product_name="Baie en allocation",
                    quantity=2,
                    unit_price=Decimal("310000"),
                )
            ],
            shipping_fee_amount=Decimal("15000"),
            send_email=False,
        ),
        db_session,
        seed.admin,
    )
    # A detached stand-in: the route commits, which expires an ORM user.
    buyer = await _buyer(db_session, seed)
    stand_in = cast(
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
    await cart_routes.accept_my_quote(quote_id, db_session, stand_in)
    checkout = await checkout_my_cart(
        db_session,
        await _buyer(db_session, seed),
        CheckoutRequest(
            shipping_address="1 rue du Test, Papeete",
            cgv_accepted=True,
            quote_request_id=quote_id,
        ),
    )
    order = await db_session.get(Order, checkout.order_id)
    assert order is not None
    # Price and delivery come from the quote, not from the catalogue.
    assert order.shipping_fee_amount == Decimal("15000.00")
    assert order.total_amount == Decimal("635000.00")
    lines = (
        await db_session.exec(
            select(OrderLine).where(col(OrderLine.order_id) == order.id)
        )
    ).all()
    assert [(line.product_id, line.quantity, line.unit_price) for line in lines] == [
        (seed.rack, 2, Decimal("310000.00"))
    ]


async def test_an_article_on_quote_is_published_without_a_price_and_shows_none(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    listed = set(
        (
            await db_session.exec(
                select(Product.id).where(*crud_product.storefront_conditions())
            )
        ).all()
    )
    # « none » never priced, « from » without a price: both on the storefront;
    # an article sold directly without weight is not.
    assert {seed.rack, seed.router, seed.foreign} <= listed
    assert seed.loose not in listed
    rows = {
        pid: await db_session.get(Product, pid)
        for pid in (seed.rack, seed.router, seed.foreign, seed.loose)
    }
    assert await publication_blockers(db_session, cast(Product, rows[seed.rack])) == []
    assert (
        await publication_blockers(db_session, cast(Product, rows[seed.router])) == []
    )
    assert await publication_blockers(db_session, cast(Product, rows[seed.loose])) == [
        "weight_missing"
    ]

    shown = {
        p.id: p
        for p in await publish_with_availability(
            db_session,
            [rows[seed.rack], rows[seed.router], rows[seed.foreign]],
            customer=None,
        )
    }
    for pid in (seed.rack, seed.router, seed.foreign):
        # « Sur devis »: no price leaves the API, whatever the hint.
        assert (shown[pid].sale_mode, shown[pid].quote_price_hint) == ("quote", "none")
        assert Decimal(shown[pid].base_price) == Decimal("0")
        assert shown[pid].sale_price_cached is None

    # Its page asks the import modes: none priced, rather than an error.
    hub = Place(name="Hub", type="warehouse", is_warehouse=True, country="FR")
    papeete = Place(
        name="Papeete", type="warehouse", is_warehouse=True, customs_clearance=True
    )
    db_session.add_all([hub, papeete])
    await db_session.flush()
    db_session.add(
        ShippingRoute(
            name="Fret aérien",
            from_place_id=hub.id,
            to_place_id=papeete.id,
            mode="air",
            price_per_kg=Decimal("900"),
            service_level="express",
        )
    )
    await db_session.commit()
    for pid in (seed.rack, seed.foreign):
        modes = await get_product_shipping_modes(pid, db_session, None)
        assert modes.shipping_modes == []
