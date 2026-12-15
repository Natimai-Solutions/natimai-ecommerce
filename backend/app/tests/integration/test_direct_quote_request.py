"""Integration tests (real DB): a quote request made from a page, without a
cart (lot B of the brand and quote chantier) — from a brand page with a need
only, from a product page with articles priced by the server, its origin in
the back office, and the whole way to the cart at the quoted price."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Request
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.pagination import Pagination
from app.api.routes import cart as cart_routes
from app.api.routes import quote_direct
from app.api.routes.admin_quote_requests import (
    get_quote_request,
    issue_quote_request,
    list_quote_requests,
)
from app.api.routes.quote_direct import (
    DirectQuoteItem,
    DirectQuoteRequestSubmit,
    create_direct_quote_request,
)
from app.core.config import settings
from app.core.errors import AppError
from app.features.cart.models.quote_request import (
    QuoteContext,
    QuoteRequest,
    QuoteRequestStatus,
)
from app.features.cart.services.quote import QuoteIssueBody, QuoteLine
from app.features.product.models.brand import Brand
from app.features.product.models.product import PricingMode, Product
from app.features.user.models.user import User


def _request() -> Request:
    """The route reads only the client address and the captcha header."""
    return cast(
        Request, SimpleNamespace(headers={}, client=SimpleNamespace(host="10.0.0.2"))
    )


@pytest.fixture
def mailed(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The support e-mails, captured (always delivered)."""
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "support@example.pf")
    sent: list[dict[str, Any]] = []

    async def _deliver(**kwargs: Any) -> bool:
        sent.append(kwargs)
        return True

    monkeypatch.setattr(quote_direct, "send_quote_support_email", _deliver)

    async def _no_limit(_request: Any) -> None:
        return None

    # The visitor's limit counts in Redis across runs: checked on its own below.
    monkeypatch.setattr(quote_direct, "_guest_rate_limit", _no_limit)
    return sent


async def _seed(session: AsyncSession) -> SimpleNamespace:
    brand = Brand(name="QNAP", slug=f"qnap-{uuid.uuid4().hex[:6]}")
    hidden = Brand(
        name="Inconnue", slug=f"x-{uuid.uuid4().hex[:6]}", is_validated=False
    )
    nas = Product(
        name="NAS 4 baies",
        vendor_part_number="TS-464",
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal("98000"),
    )
    buyer = User(
        email=f"buyer+{uuid.uuid4().hex[:8]}@test.local",
        full_name="Teva Pro",
        is_active=True,
        hashed_password="x",
    )
    admin = User(
        email=f"admin+{uuid.uuid4().hex[:8]}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    session.add_all([brand, hidden, nas, buyer, admin])
    await session.flush()
    seed = SimpleNamespace(
        brand_id=brand.id,
        hidden_id=hidden.id,
        nas_id=nas.id,
        buyer=cast(
            User,
            SimpleNamespace(
                id=buyer.id,
                email=buyer.email,
                full_name="Teva Pro",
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


@pytest.mark.asyncio
async def test_a_visitor_describes_a_need_from_a_brand_page(
    db_session: AsyncSession, mailed: list[dict[str, Any]]
) -> None:
    seed = await _seed(db_session)
    response = await create_direct_quote_request(
        DirectQuoteRequestSubmit(
            context_type=QuoteContext.BRAND,
            context_id=seed.brand_id,
            notes="Un NAS pour 10 postes, sauvegarde nocturne.",
            customer_email="Visiteur@Example.PF",
            customer_name="Visiteur",
        ),
        _request(),
        db_session,
        None,
    )
    assert response.email_delivered is True
    row = (
        await db_session.exec(
            select(
                QuoteRequest.context_type,
                QuoteRequest.context_id,
                QuoteRequest.user_id,
                QuoteRequest.email,
            ).where(col(QuoteRequest.id) == response.quote_request_id)
        )
    ).one()
    assert tuple(row) == ("brand", seed.brand_id, None, "visiteur@example.pf")
    # The shop's e-mail names where the request comes from.
    assert len(mailed) == 1 and "QNAP" in mailed[0]["text"]


@pytest.mark.usefixtures("mailed")
@pytest.mark.asyncio
async def test_the_server_prices_the_articles_of_a_product_page_request(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    response = await create_direct_quote_request(
        DirectQuoteRequestSubmit(
            context_type=QuoteContext.PRODUCT,
            context_id=seed.nas_id,
            items=[DirectQuoteItem(product_id=seed.nas_id, quantity=3)],
            notes="Installés et configurés.",
        ),
        _request(),
        db_session,
        seed.buyer,
    )
    snapshot = (
        await db_session.exec(
            select(QuoteRequest.items_snapshot).where(
                col(QuoteRequest.id) == response.quote_request_id
            )
        )
    ).one()
    line = (snapshot or {})["items"][0]
    assert line["product_id"] == str(seed.nas_id)
    assert line["product_name"] == "NAS 4 baies"
    assert Decimal(line["unit_price"]) == Decimal("98000")
    assert Decimal((snapshot or {})["subtotal_amount"]) == Decimal("294000")


@pytest.mark.asyncio
async def test_a_request_needs_a_text_or_an_article(
    db_session: AsyncSession, mailed: list[dict[str, Any]]
) -> None:
    seed = await _seed(db_session)
    with pytest.raises(AppError) as empty:
        await create_direct_quote_request(
            DirectQuoteRequestSubmit(
                context_type=QuoteContext.BRAND, context_id=seed.brand_id, notes="  "
            ),
            _request(),
            db_session,
            seed.buyer,
        )
    assert empty.value.code == "cart.quote.need_required"
    assert mailed == []


@pytest.mark.usefixtures("mailed")
@pytest.mark.asyncio
@pytest.mark.parametrize("which", ["hidden", "unknown", "cart"])
async def test_a_page_that_is_not_shown_cannot_be_named(
    db_session: AsyncSession, which: str
) -> None:
    seed = await _seed(db_session)
    context_type, context_id = {
        "hidden": (QuoteContext.BRAND, seed.hidden_id),
        "unknown": (QuoteContext.PRODUCT, uuid.uuid4()),
        "cart": (QuoteContext.CART, None),
    }[which]
    with pytest.raises(AppError) as missing:
        await create_direct_quote_request(
            DirectQuoteRequestSubmit(
                context_type=context_type, context_id=context_id, notes="Bonjour"
            ),
            _request(),
            db_session,
            seed.buyer,
        )
    assert missing.value.code == "cart.quote.context_not_found"


@pytest.mark.usefixtures("mailed")
@pytest.mark.asyncio
async def test_from_a_brand_page_to_the_cart_at_the_quoted_price(
    db_session: AsyncSession,
) -> None:
    """The request has no article; the admin picks one from the catalogue;
    the customer orders it at the price granted."""
    seed = await _seed(db_session)
    response = await create_direct_quote_request(
        DirectQuoteRequestSubmit(
            context_type=QuoteContext.BRAND,
            context_id=seed.brand_id,
            notes="Quel NAS pour 10 postes ?",
        ),
        _request(),
        db_session,
        seed.buyer,
    )
    quote_id = response.quote_request_id

    listed = await list_quote_requests(
        db_session, seed.admin, Pagination(0, 100), context_type=QuoteContext.BRAND
    )
    assert [(q.quote_request_id, q.context_name) for q in listed] == [
        (quote_id, "QNAP")
    ]
    assert (
        await list_quote_requests(
            db_session,
            seed.admin,
            Pagination(0, 100),
            context_type=QuoteContext.PRODUCT,
        )
        == []
    )
    detail = await get_quote_request(quote_id, db_session, seed.admin)
    assert detail.context_type == "brand" and detail.proposed_lines == []

    await issue_quote_request(
        quote_id,
        QuoteIssueBody(
            lines=[
                QuoteLine(
                    product_id=seed.nas_id,
                    product_name="NAS 4 baies",
                    quantity=2,
                    unit_price=Decimal("90000"),
                )
            ],
            send_email=False,
        ),
        db_session,
        seed.admin,
    )
    cart = await cart_routes.accept_my_quote(quote_id, db_session, seed.buyer)
    assert [
        (i.product_id, i.quantity, Decimal(str(i.unit_price))) for i in cart.items
    ] == [(seed.nas_id, 2, Decimal("90000"))]
    status = (
        await db_session.exec(
            select(QuoteRequest.status).where(col(QuoteRequest.id) == quote_id)
        )
    ).one()
    assert status == QuoteRequestStatus.QUOTED.value
