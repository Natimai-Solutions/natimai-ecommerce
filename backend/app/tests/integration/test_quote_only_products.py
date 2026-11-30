"""Integration tests (real DB): products sold on quote only (lot C of the
brand and quote chantier) — the cart refuses them (a variant follows its
parent), a quote request takes them, the accepted quote puts them in the cart
at the quoted price, and a hidden price never leaves the public API."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Request
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import cart as cart_routes
from app.api.routes import quote_direct
from app.api.routes.admin_quote_requests import issue_quote_request
from app.api.routes.quote_direct import (
    DirectQuoteItem,
    DirectQuoteRequestSubmit,
    create_direct_quote_request,
)
from app.core.config import settings
from app.core.errors import AppError
from app.features.cart.models.cart import CartItemAddRequest
from app.features.cart.models.quote_request import QuoteContext
from app.features.cart.services.quote import QuoteIssueBody, QuoteLine
from app.features.inventory.services.availability import (
    STAFF,
    publish_with_availability,
)
from app.features.product.models.product import (
    PricingMode,
    Product,
    QuotePriceHint,
    SaleMode,
)
from app.features.user.models.user import User

pytestmark = pytest.mark.asyncio


def _request() -> Request:
    return cast(
        Request, SimpleNamespace(headers={}, client=SimpleNamespace(host="10.0.0.3"))
    )


@pytest.fixture(autouse=True)
def _support_mail(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "support@example.pf")

    async def _deliver(**_: Any) -> bool:
        return True

    monkeypatch.setattr(quote_direct, "_send_quote_support_email", _deliver)


def _product(name: str, **fields: Any) -> Product:
    values: dict[str, Any] = {
        "pricing_mode": PricingMode.FIXED,
        "base_price": Decimal("450000"),
        "supplier_quantity": Decimal("3"),
    }
    return Product(name=name, **{**values, **fields})


async def _seed(session: AsyncSession) -> SimpleNamespace:
    rack = _product(
        "Baie de stockage 8 disques",
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.NONE,
    )
    switch = _product(
        "Switch 48 ports",
        sale_mode=SaleMode.QUOTE,
        quote_price_hint=QuotePriceHint.FROM,
    )
    session.add_all([rack, switch])
    await session.flush()
    # A variant of a parent on quote: on quote as well.
    variant = _product("Baie — 16 To", parent_product_id=rack.id)
    plain = _product("Disque 8 To", base_price=Decimal("32000"))
    buyer = User(
        email=f"buyer+{uuid.uuid4().hex[:8]}@test.local",
        is_active=True,
        hashed_password="x",
    )
    admin = User(
        email=f"admin+{uuid.uuid4().hex[:8]}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    session.add_all([variant, plain, buyer, admin])
    await session.flush()
    seed = SimpleNamespace(
        rack_id=rack.id,
        switch_id=switch.id,
        variant_id=variant.id,
        plain_id=plain.id,
        buyer=cast(
            User,
            SimpleNamespace(
                id=buyer.id,
                email=buyer.email,
                full_name=None,
                phone=None,
                price_group_id=None,
                is_superuser=False,
            ),
        ),
        admin=cast(
            User, SimpleNamespace(id=admin.id, email=admin.email, full_name="Admin")
        ),
    )
    await session.commit()
    return seed


async def test_the_cart_refuses_a_product_sold_on_quote(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    for product_id in (seed.rack_id, seed.variant_id):
        with pytest.raises(AppError) as refused:
            await cart_routes.add_cart_item(
                db_session,
                seed.buyer,
                CartItemAddRequest(product_id=product_id, quantity=1),
            )
        assert refused.value.code == "cart.item.quote_only"
    # A product sold directly still goes in.
    cart = await cart_routes.add_cart_item(
        db_session, seed.buyer, CartItemAddRequest(product_id=seed.plain_id, quantity=1)
    )
    assert [i.product_id for i in cart.items] == [seed.plain_id]


async def test_an_accepted_quote_puts_it_in_the_cart_at_the_quoted_price(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    response = await create_direct_quote_request(
        DirectQuoteRequestSubmit(
            context_type=QuoteContext.PRODUCT,
            context_id=seed.rack_id,
            items=[DirectQuoteItem(product_id=seed.rack_id, quantity=1)],
            notes="Installée dans notre local technique.",
        ),
        _request(),
        db_session,
        seed.buyer,
    )
    await issue_quote_request(
        response.quote_request_id,
        QuoteIssueBody(
            lines=[
                QuoteLine(
                    product_id=seed.rack_id,
                    product_name="Baie de stockage 8 disques",
                    quantity=1,
                    unit_price=Decimal("430000"),
                )
            ],
            send_email=False,
        ),
        db_session,
        seed.admin,
    )
    cart = await cart_routes.accept_my_quote(
        response.quote_request_id, db_session, seed.buyer
    )
    assert [(i.product_id, Decimal(str(i.unit_price))) for i in cart.items] == [
        (seed.rack_id, Decimal("430000"))
    ]


async def test_a_hidden_price_never_leaves_the_public_api(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    rows = [
        await db_session.get(Product, pid)
        for pid in (seed.rack_id, seed.switch_id, seed.variant_id, seed.plain_id)
    ]
    shown = {
        p.id: p
        for p in await publish_with_availability(db_session, rows, customer=None)
    }
    rack, switch, variant, plain = (
        shown[seed.rack_id],
        shown[seed.switch_id],
        shown[seed.variant_id],
        shown[seed.plain_id],
    )
    assert (rack.sale_mode, Decimal(rack.base_price)) == ("quote", Decimal("0"))
    assert rack.sale_price_cached is None
    # « À partir de »: the price stays, the mode says it is indicative.
    assert (switch.sale_mode, Decimal(switch.base_price)) == (
        "quote",
        Decimal("450000"),
    )
    # The variant follows its parent, price hidden too.
    assert (variant.sale_mode, variant.quote_price_hint) == ("quote", "none")
    assert Decimal(variant.base_price) == Decimal("0")
    assert (plain.sale_mode, Decimal(plain.base_price)) == ("direct", Decimal("32000"))

    # The back office keeps every price.
    staff = {
        p.id: p
        for p in await publish_with_availability(db_session, rows, customer=STAFF)
    }
    assert Decimal(staff[seed.rack_id].base_price) == Decimal("450000")
