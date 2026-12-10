"""Integration (real DB): a quote request made from a product page goes all the
way to an order (lot B of the brand and quote chantier, review of 01/12/2026).

The customer asks from a product with variants before choosing one: the
request keeps the parent, the back office is told it cannot be ordered and
refuses to issue the quote with it; the admin picks the variant from the
catalogue search (orderable articles only, at the requester's price), issues
the quote, and the customer orders it at the quoted price."""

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
from app.api.routes import messaging as customer_routes
from app.api.routes import quote_direct
from app.api.routes.admin_quote_requests import (
    get_quote_request,
    issue_quote_request,
    search_quote_catalogue,
)
from app.api.routes.cart import checkout_my_cart
from app.api.routes.quote_direct import (
    DirectQuoteItem,
    DirectQuoteRequestSubmit,
    create_direct_quote_request,
)
from app.core.config import settings
from app.core.errors import AppError
from app.features.cart.models.cart import CheckoutRequest
from app.features.cart.models.quote_request import QuoteContext, QuoteRequest
from app.features.cart.services.quote import QuoteIssueBody, QuoteLine
from app.features.inventory.models.inventory import Inventory
from app.features.messaging.links import conversation_about
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.product.models.price_group import PriceGroup
from app.features.product.models.product import PricingMode, Product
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
    monkeypatch.setattr(
        "app.features.order.services.checkout.refresh_supplier_availability", _nothing
    )


def _request(ip: str = "10.0.0.7") -> Request:
    return cast(Request, SimpleNamespace(headers={}, client=SimpleNamespace(host=ip)))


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
    tag = uuid.uuid4().hex[:6]
    pro = PriceGroup(
        code=f"pro-{tag}",
        label="Professionnel",
        discount_pct=Decimal("10"),
        margin_rate_pct=Decimal("0"),
    )
    session.add(pro)
    await session.flush()
    parent = _product(f"Onduleur {tag}", has_variants=True, variants_optional=False)
    session.add(parent)
    await session.flush()
    variant = _product(f"Onduleur {tag} 1500 VA", parent_product_id=parent.id)
    archived = _product(f"Onduleur {tag} ancien", is_active=False)
    buyer = User(
        email=f"buyer+{tag}@test.local",
        is_active=True,
        is_verified=True,
        hashed_password="x",
        price_group_id=pro.id,
    )
    admin = User(
        email=f"admin+{tag}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    session.add_all([variant, archived, buyer, admin])
    await session.flush()
    session.add(
        Inventory(
            product_id=variant.id,
            quantity=Decimal("10.00"),
            compute_from_movements=False,
        )
    )
    seed = SimpleNamespace(
        tag=tag,
        parent=parent.id,
        variant=variant.id,
        archived=archived.id,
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
            price_group_id=buyer.price_group_id,
            is_superuser=False,
        ),
    )


async def test_from_a_product_page_request_to_an_order(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    # Asked from the product page before a variant was chosen, no text.
    response = await create_direct_quote_request(
        DirectQuoteRequestSubmit(
            context_type=QuoteContext.PRODUCT,
            context_id=seed.parent,
            items=[DirectQuoteItem(product_id=seed.parent, quantity=3)],
        ),
        _request(),
        db_session,
        await _stand_in(db_session, seed),
    )
    quote_id = response.quote_request_id

    # The conversation names the page, not a cart that was never sent.
    conversation = await conversation_about(db_session, "quote_request", quote_id)
    assert conversation is not None
    seen = await customer_routes.get_my_conversation(
        conversation.id, db_session, await _buyer(db_session, seed)
    )
    first = seen.messages[0].body
    assert f"Onduleur {seed.tag}" in first
    assert "panier" not in first and "cart" not in first

    # The back office: the parent line is marked, its storefront page linked.
    detail = await get_quote_request(quote_id, db_session, seed.admin)
    assert [(ln.product_id, ln.order_blocker) for ln in detail.proposed_lines] == [
        (seed.parent, "cart.product.has_variants")
    ]
    assert detail.context_url == (
        f"{settings.FRONTEND_HOST.rstrip('/')}/produit/{seed.parent}"
    )
    assert detail.default_validity_days == 15

    # Issuing with the parent is refused: the customer could never order it.
    with pytest.raises(AppError) as refused:
        await issue_quote_request(
            quote_id,
            QuoteIssueBody(
                lines=[
                    QuoteLine(
                        product_id=seed.parent,
                        product_name="Onduleur",
                        quantity=3,
                        unit_price=Decimal("40000"),
                    )
                ],
                send_email=False,
            ),
            db_session,
            seed.admin,
        )
    assert refused.value.code == "quote.line_not_orderable"
    assert refused.value.details["reason"] == "cart.product.has_variants"
    status = (
        await db_session.exec(
            select(QuoteRequest.status).where(col(QuoteRequest.id) == quote_id)
        )
    ).one()
    assert status == "requested"

    # The catalogue search offers the variant only (not the parent nor the
    # archived article), at the requester's price (group discount of 10 %).
    found = await search_quote_catalogue(
        quote_id, db_session, seed.admin, search=f"Onduleur {seed.tag}"
    )
    assert [(item.product_id, item.unit_price) for item in found] == [
        (seed.variant, Decimal("40500"))
    ]

    await issue_quote_request(
        quote_id,
        QuoteIssueBody(
            lines=[
                QuoteLine(
                    product_id=seed.variant,
                    product_name=found[0].name,
                    quantity=3,
                    unit_price=Decimal("39000"),
                )
            ],
            shipping_fee_amount=Decimal("3000"),
            send_email=False,
        ),
        db_session,
        seed.admin,
    )
    await cart_routes.accept_my_quote(
        quote_id, db_session, await _stand_in(db_session, seed)
    )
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
    assert order.shipping_fee_amount == Decimal("3000.00")
    assert order.total_amount == Decimal("120000.00")
    lines = (
        await db_session.exec(
            select(OrderLine).where(col(OrderLine.order_id) == order.id)
        )
    ).all()
    assert [(ln.product_id, ln.quantity, ln.unit_price) for ln in lines] == [
        (seed.variant, 3, Decimal("39000.00"))
    ]
    converted = (
        await db_session.exec(
            select(QuoteRequest.order_id).where(col(QuoteRequest.id) == quote_id)
        )
    ).one()
    assert converted == order.id


async def test_a_visitor_counts_against_the_public_form_limit(
    db_session: AsyncSession,
) -> None:
    """Five requests per address and 10 minutes for a visitor, as the guest
    form (shared counter), not the accounts' ten."""
    seed = await _seed(db_session)
    ip = f"10.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}.9"
    payload = DirectQuoteRequestSubmit(
        context_type=QuoteContext.PRODUCT,
        context_id=seed.variant,
        notes="Un onduleur pour une baie.",
        customer_email=f"visiteur+{seed.tag}@example.pf",
    )
    for _ in range(5):
        await create_direct_quote_request(payload, _request(ip), db_session, None)
    with pytest.raises(AppError) as limited:
        await create_direct_quote_request(payload, _request(ip), db_session, None)
    assert limited.value.code == "guest_quote.rate_limited"


async def test_the_catalogue_search_reads_past_unorderable_matches(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first matches by name cannot be ordered (draft, no price): the
    orderable ones further down the alphabet are still found."""
    from app.api.routes import admin_quote_requests

    monkeypatch.setattr(admin_quote_requests, "_CATALOGUE_CANDIDATES", 3)
    seed = await _seed(db_session)
    word = f"Toner {seed.tag}"
    # Alphabetically first: a draft, a fixed price of 0, and an article
    # whose cost has no currency rate (only Python can tell).
    db_session.add_all(
        [
            _product(f"{word} A", is_draft=True),
            _product(f"{word} B", base_price=Decimal("0")),
            *[
                _product(
                    f"{word} C{i}",
                    pricing_mode=PricingMode.DOMESTIC,
                    cost_amount=Decimal("10"),
                    cost_currency="ZZZ",
                )
                for i in range(4)
            ],
            _product(f"{word} D"),
            _product(f"{word} E"),
        ]
    )
    await db_session.commit()
    response = await create_direct_quote_request(
        DirectQuoteRequestSubmit(
            context_type=QuoteContext.PRODUCT,
            context_id=seed.variant,
            items=[DirectQuoteItem(product_id=seed.variant, quantity=1)],
        ),
        _request(),
        db_session,
        await _stand_in(db_session, seed),
    )

    found = await search_quote_catalogue(
        response.quote_request_id, db_session, seed.admin, search=word, limit=2
    )
    assert [item.name for item in found] == [f"{word} D", f"{word} E"]
