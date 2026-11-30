"""A quote request made from a page, without a cart (lot B of the brand and
quote chantier).

From a brand page (« a NAS for 10 workstations »), a product page (« 12 of
them, installed ») or a configuration, a customer — signed in or not — sends
a need and zero, one or several articles. The server reads every article's
name, reference and price itself: nothing priced comes from the browser.

The request then follows the path of the cart requests: stored before the
e-mail, e-mailed to the support address, a sales conversation opened, the
same back-office screen.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, Field

from app.api.deps import CurrentUserOptional, SessionDep, module_required
from app.api.routes.cart import (
    _get_active_product_or_404,
    _render_quote_email,
    _send_quote_support_email,
)
from app.core import runtime_settings
from app.core.captcha import require_captcha
from app.core.config import reference_currency
from app.core.errors import AppError
from app.core.operator_messages import operator_text
from app.core.rate_limit import rate_limited
from app.features.cart.crud.quote_request import crud_quote_request
from app.features.cart.models.quote_request import (
    QuoteContext,
    QuoteRequest,
    QuoteRequestCreate,
    QuoteRequestResponse,
    QuoteRequestStatus,
)
from app.features.messaging.links import open_for_quote
from app.features.product.models.brand import Brand
from app.features.product.models.product import Product
from app.features.product.services.packs import published_pack_name
from app.utils.money import quantize_amount

router = APIRouter(prefix="/cart", tags=["cart"])

#: Lines a page request may carry (a configuration has a handful).
MAX_DIRECT_ITEMS = 50

#: Errors of the catalogue pricing that leave the line to the admin's price
#: (a parent with variants, a product not priced yet): the request is a
#: question, not a sale.
_PRICE_LATER = frozenset({"cart.product.has_variants", "cart.product.not_purchasable"})

#: Contexts a page request may name (the cart has its own endpoints).
PAGE_CONTEXTS = frozenset({QuoteContext.BRAND, QuoteContext.PRODUCT, QuoteContext.PACK})


class DirectQuoteItem(BaseModel):
    """An article of a page request: what, how many, on which import mode."""

    product_id: uuid.UUID
    quantity: int = Field(ge=1, le=9999)
    import_service_level: str | None = Field(default=None, max_length=50)


class DirectQuoteRequestSubmit(BaseModel):
    """A quote request from a page. A visitor leaves an e-mail (and passes
    the captcha); a signed-in customer's contact comes from the account."""

    context_type: QuoteContext
    context_id: uuid.UUID | None = None
    items: list[DirectQuoteItem] = Field(
        default_factory=list, max_length=MAX_DIRECT_ITEMS
    )
    notes: str | None = Field(default=None, max_length=2000)
    shipping_address: str | None = Field(default=None, max_length=500)
    customer_email: str | None = Field(default=None, max_length=255)
    customer_name: str | None = Field(default=None, max_length=255)
    customer_phone: str | None = Field(default=None, max_length=255)


async def context_name(
    session: SessionDep, context_type: str, context_id: uuid.UUID | None
) -> str:
    """The name of what a page request is about, or ``cart.quote.context_not_found``
    when it does not exist (or is not shown on the shop)."""
    name: str | None = None
    if context_id is not None:
        if context_type == QuoteContext.BRAND:
            brand = await session.get(Brand, context_id)
            if brand is not None and brand.is_validated:
                name = brand.name
        elif context_type == QuoteContext.PRODUCT:
            product = await session.get(Product, context_id)
            if product is not None and product.is_active and product.is_admin_active:
                name = product.name
        elif context_type == QuoteContext.PACK:
            name = await published_pack_name(session, context_id)
    if not name:
        raise AppError(
            code="cart.quote.context_not_found",
            status_code=404,
            message="This page is no longer available: send your request from the catalogue.",
            details={
                "context_type": str(context_type),
                "context_id": str(context_id) if context_id else None,
            },
        )
    return name


async def _priced_line(
    session: SessionDep, item: DirectQuoteItem, user: Any, currency: str
) -> dict[str, str | None]:
    """The snapshot line of an article, priced by the server for ``user``."""
    product = await session.get(Product, item.product_id)
    if product is None or not product.is_active or not product.is_admin_active:
        raise AppError(
            code="cart.product.not_found",
            status_code=404,
            message="This item is no longer for sale.",
            details={"product_id": str(item.product_id)},
        )
    unit_price = Decimal("0.00")
    try:
        priced = await _get_active_product_or_404(
            session,
            product_id=item.product_id,
            user=user,
            service_level=item.import_service_level,
            allow_quote_only=True,
        )
        unit_price = quantize_amount(Decimal(str(priced.base_price or 0)), currency)
    except AppError as exc:
        if exc.code not in _PRICE_LATER:
            raise
    line_total = quantize_amount(unit_price * item.quantity, currency)
    return {
        "product_id": str(product.id),
        "product_name": product.name,
        "image_url": getattr(product, "image_url", None)
        or getattr(product, "supplier_image_url", None),
        "quantity": str(item.quantity),
        "unit_price": str(unit_price),
        "line_total": str(line_total),
        "import_service_level": item.import_service_level,
    }


def _support_email_unavailable() -> AppError:
    return AppError(
        code="cart.quote.unavailable",
        status_code=503,
        message="Quote requests are unavailable at the moment.",
        details={"setting": "EMAIL_SUPPORT"},
    )


@router.post(
    "/quote-request/direct",
    dependencies=[
        Depends(module_required("quotes")),
        # Same bucket as the cart request: one e-mail to the shop each.
        Depends(rate_limited("quote_request", limit=10, window_seconds=600)),
    ],
    response_model=QuoteRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_direct_quote_request(
    payload: DirectQuoteRequestSubmit,
    request: Request,
    session: SessionDep,
    current_user: CurrentUserOptional,
) -> QuoteRequestResponse:
    """Send a quote request from a brand, product or configuration page."""
    if current_user is None:
        await require_captcha(request, session)
    support_email = str(
        await runtime_settings.get("email_support", session) or ""
    ).strip()
    if not support_email:
        raise _support_email_unavailable()

    if payload.context_type not in PAGE_CONTEXTS:
        raise AppError(
            code="cart.quote.context_not_found",
            status_code=404,
            message="This page is no longer available: send your request from the catalogue.",
            details={"context_type": str(payload.context_type), "context_id": None},
        )
    about = await context_name(session, payload.context_type, payload.context_id)

    notes = (payload.notes or "").strip() or None
    if not payload.items and not notes:
        raise AppError(
            code="cart.quote.need_required",
            status_code=400,
            message="Describe your need or choose at least one item.",
            details={"field": "notes"},
        )

    if current_user is not None:
        email = str(current_user.email)
        full_name = current_user.full_name
        phone = current_user.phone
    else:
        email = (payload.customer_email or "").strip().lower()
        full_name = (payload.customer_name or "").strip() or None
        phone = (payload.customer_phone or "").strip() or None
        if not email or "@" not in email:
            raise AppError(
                code="cart.quote.invalid_email",
                status_code=400,
                message="Invalid e-mail address.",
                details={"field": "customer_email"},
            )

    currency = reference_currency()
    item_snapshots = [
        await _priced_line(session, item, current_user, currency)
        for item in payload.items
    ]
    subtotal_amount = quantize_amount(
        sum(
            (Decimal(str(line["line_total"])) for line in item_snapshots), Decimal("0")
        ),
        currency,
    )
    origin = operator_text(f"quote.origin.{payload.context_type.value}", name=about)

    summary = [
        (operator_text("quote.origin"), origin),
        (operator_text("quote.email"), email),
        (operator_text("quote.name"), full_name or "n/a"),
        (operator_text("quote.phone"), phone or "n/a"),
        (operator_text("quote.address"), payload.shipping_address or "n/a"),
        (operator_text("quote.notes"), notes or "n/a"),
    ]
    if current_user is not None:
        summary.insert(1, (operator_text("quote.user"), str(current_user.id)))
    subject, text_body, html_body = _render_quote_email(
        subtitle=operator_text("quote.subtitle_page", origin=origin),
        contact=email,
        summary=summary,
        currency=currency,
        item_snapshots=item_snapshots,
        subtotal_amount=subtotal_amount,
    )

    quote_request = await crud_quote_request.create_draft(
        session=session,
        data=QuoteRequestCreate(
            user_id=current_user.id if current_user else None,
            cart_id=None,
            email=email,
            phone=phone,
            full_name=full_name,
            shipping_address=payload.shipping_address,
            notes=notes,
            status=QuoteRequestStatus.REQUESTED,
            context_type=payload.context_type.value,
            context_id=payload.context_id,
            items_snapshot={
                "currency": currency,
                "subtotal_amount": str(subtotal_amount),
                "items": item_snapshots,
            },
        ),
        user=current_user,
    )
    await open_for_quote(session, quote_request, customer=current_user, about=about)
    # Read before the commit: it expires the instance (MissingGreenlet).
    quote_request_id = quote_request.id
    await session.commit()

    email_delivered = await _send_quote_support_email(
        session=session,
        recipient=support_email,
        subject=subject,
        text=text_body,
        html=html_body,
        metadata={
            "event_type": "quote.requested.page",
            "quote_request_id": str(quote_request_id),
            "context_type": payload.context_type.value,
            "item_count": len(item_snapshots),
        },
    )
    if not email_delivered:
        failed = await session.get(QuoteRequest, quote_request_id)
        if failed is not None:
            failed.status = QuoteRequestStatus.EMAIL_FAILED
            session.add(failed)
            await session.commit()

    return QuoteRequestResponse(
        quote_request_id=quote_request_id,
        email_delivered=email_delivered,
        message=(
            "Quote request created and support notified"
            if email_delivered
            else "Quote request created but support email failed"
        ),
    )
