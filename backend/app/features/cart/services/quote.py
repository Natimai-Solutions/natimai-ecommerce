"""Issuing a quote (« devis ») from a quote request, and turning it into an
order.

The request is what the customer sent and is never edited. The quote is the
admin's answer: the lines at the price granted, the delivery fee, a validity
date, a message — frozen in ``QuoteRequest.quote_snapshot`` under a
``DEV-AAAA-NNNNN`` number, rendered as a PDF on demand and e-mailed to the
customer. Until ``valid_until`` the customer converts it into an order from
their account: the checkout then bills the quoted prices, not the catalogue.
"""

from __future__ import annotations

import functools
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import anyio
from fastapi import Response
from pydantic import BaseModel, Field
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.config import settings
from app.core.errors import AppError
from app.features.cart.models.quote_request import QuoteRequest, QuoteRequestStatus
from app.features.invoice.services.invoice_service import _seller_identity
from app.features.invoice.services.numbering import (
    allocate_quote_number,
    fiscal_year_of,
    shop_local,
)
from app.features.invoice.services.pdf import (
    PdfRenderingUnavailableError,
    quote_pdf_filename,
    render_quote_pdf,
)
from app.features.notification.email_renderer import render_email
from app.features.notification.mailer import send_email
from app.features.place.crud import crud_place
from app.features.place.models import Place
from app.features.product.models.product import Product
from app.features.product.services.publication import publication_blockers
from app.features.shipping.services.last_leg import resolve_last_leg_options
from app.utils.money import quantize_amount

logger = logging.getLogger(__name__)

#: Default validity of a quote, from its issue date, when the setting
#: ``quote_validity_days`` cannot be read.
QUOTE_VALIDITY_DAYS = 15


async def default_validity_days(session: AsyncSession) -> int:
    """The validity the shop gives a quote by default (setting, in days)."""
    try:
        value = int(await runtime_settings.get("quote_validity_days", session))
    except (TypeError, ValueError):
        return QUOTE_VALIDITY_DAYS
    return value if value > 0 else QUOTE_VALIDITY_DAYS


class QuoteLine(BaseModel):
    """A line of the quote as the admin grants it."""

    product_id: uuid.UUID | None = None
    product_name: str = Field(max_length=255)
    quantity: int = Field(ge=1)
    unit_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    #: Import mode the requested price was computed on (rapide, économique…);
    #: the accepted quote puts the line back in the cart on it.
    import_service_level: str | None = Field(default=None, max_length=50)


class QuoteDelivery(BaseModel):
    """The delivery the quote's fee pays for. No ``delivery_type``: the shop
    arranges it (a destination no mode serves, a special transport)."""

    delivery_type: str | None = Field(default=None, max_length=50)
    #: The pickup point of a pickup mode.
    pickup_place_id: uuid.UUID | None = None
    #: Destination zone (island) the fee was made for.
    place_id: uuid.UUID | None = None


@dataclass(frozen=True)
class QuotedDelivery:
    """The delivery frozen in an issued quote, as the checkout reads it."""

    delivery_type: str | None
    label: str | None
    pickup_place_id: uuid.UUID | None
    pickup_place_name: str | None
    place_id: uuid.UUID | None
    place_name: str | None

    def serves(self, destination_chain: list[uuid.UUID]) -> bool:
        """The zone the fee was made for holds this destination. A pickup is
        collected at the same counter wherever the customer lives."""
        return (
            self.place_id is None
            or self.pickup_place_id is not None
            or self.place_id in destination_chain
        )


class QuoteIssueBody(BaseModel):
    """What the admin fills in to issue (or re-issue) the quote."""

    lines: list[QuoteLine] = Field(min_length=1)
    shipping_fee_amount: Decimal = Field(
        default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2
    )
    #: What the fee pays for; the accepted quote is ordered with it and no
    #: other. Left out: arranged by the shop, wherever the customer lives.
    delivery: QuoteDelivery = Field(default_factory=QuoteDelivery)
    valid_until: date | None = None
    customer_message: str | None = Field(default=None, max_length=2000)
    send_email: bool = True


def proposed_lines(quote: QuoteRequest) -> list[QuoteLine]:
    """The request's cart as quote lines: the admin's starting point."""
    snapshot = quote.items_snapshot or {}
    items = snapshot.get("items") if isinstance(snapshot, dict) else None
    lines: list[QuoteLine] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        try:
            product_id = (
                uuid.UUID(str(item["product_id"])) if item.get("product_id") else None
            )
        except ValueError:
            product_id = None
        lines.append(
            QuoteLine(
                product_id=product_id,
                product_name=str(item.get("product_name") or "Article"),
                quantity=max(1, int(Decimal(str(item.get("quantity") or 1)))),
                unit_price=Decimal(str(item.get("unit_price") or 0)),
                import_service_level=(
                    str(item["import_service_level"])
                    if item.get("import_service_level")
                    else None
                ),
            )
        )
    return lines


async def order_blocker(session: AsyncSession, product_id: uuid.UUID) -> str | None:
    """Why a catalogue line could not be ordered once the quote is accepted —
    the error code the cart would raise (``cart.product.not_found``,
    ``cart.product.has_variants``, ``cart.product.not_purchasable``) — or
    ``None``. The same rules as the cart rebuilt from an accepted quote
    (``get_active_product_or_404(allow_quote_only=True)``), without pricing."""
    product = await session.get(Product, product_id)
    if product is None or not product.is_active or not product.is_admin_active:
        return "cart.product.not_found"
    if product.has_variants and not product.variants_optional:
        return "cart.product.has_variants"
    if await publication_blockers(session, product):
        return "cart.product.not_purchasable"
    return None


async def check_lines_orderable(session: AsyncSession, lines: list[QuoteLine]) -> None:
    """Refuse to issue a quote whose catalogue lines could not be ordered (a
    parent whose variant was not chosen, an archived or unpublishable
    article): the customer would accept it and fail at every attempt. A free
    line (no ``product_id``) stays allowed — the quote is then answered
    outside the shop, as before."""
    for line in lines:
        if line.product_id is None:
            continue
        reason = await order_blocker(session, line.product_id)
        if reason is not None:
            raise AppError(
                code="quote.line_not_orderable",
                status_code=409,
                message=(
                    "“{product_name}” cannot be ordered as it stands: choose a "
                    "variant or another catalogue item, or make it a free line."
                ),
                details={
                    "product_id": str(line.product_id),
                    "product_name": line.product_name,
                    "reason": reason,
                },
            )


async def _delivery_snapshot(
    session: AsyncSession, delivery: QuoteDelivery
) -> dict[str, str | None]:
    """The delivery to freeze in the quote, checked: the zone exists and the
    mode serves it, as the checkout will require."""
    chain = (
        await crud_place.get_ancestor_chain(session, place_id=delivery.place_id)
        if delivery.place_id is not None
        else []
    )
    if delivery.place_id is not None and not chain:
        raise AppError(
            code="shipping.route.served_place_unknown",
            status_code=400,
            message="Unknown or inactive places.",
            details={"place_ids": [str(delivery.place_id)]},
        )
    label = pickup_name = None
    pickup_id: uuid.UUID | None = None
    if delivery.delivery_type:
        offer = next(
            (
                candidate
                for candidate in await resolve_last_leg_options(
                    session, [place.id for place in chain]
                )
                if candidate.delivery_type == delivery.delivery_type
                and (
                    delivery.pickup_place_id is None
                    or candidate.pickup_place_id == delivery.pickup_place_id
                )
            ),
            None,
        )
        if offer is None:
            raise AppError(
                code="checkout.delivery_type.unavailable",
                status_code=400,
                message="This delivery mode is not offered for this destination.",
                details={"delivery_type": delivery.delivery_type},
            )
        label = offer.route.customer_label or None
        pickup_id = offer.pickup_place_id
        if pickup_id is not None:
            pickup = await session.get(Place, pickup_id)
            pickup_name = pickup.name if pickup is not None else None
    return {
        "delivery_type": delivery.delivery_type or None,
        "label": label,
        "pickup_place_id": str(pickup_id) if pickup_id else None,
        "pickup_place_name": pickup_name,
        "place_id": str(delivery.place_id) if delivery.place_id else None,
        "place_name": chain[0].name if chain else None,
    }


def quoted_delivery(quote: QuoteRequest) -> QuotedDelivery | None:
    """The delivery an issued quote was made for. ``None`` for a quote issued
    before it was recorded: ordered as it was promised, its fee whatever the
    mode chosen, until it expires."""
    raw = (quote.quote_snapshot or {}).get("delivery")
    if not isinstance(raw, dict):
        return None

    def place(key: str) -> uuid.UUID | None:
        value = raw.get(key)
        return uuid.UUID(str(value)) if value else None

    return QuotedDelivery(
        delivery_type=raw.get("delivery_type") or None,
        label=raw.get("label") or None,
        pickup_place_id=place("pickup_place_id"),
        pickup_place_name=raw.get("pickup_place_name") or None,
        place_id=place("place_id"),
        place_name=raw.get("place_name") or None,
    )


def quote_currency(quote: QuoteRequest) -> str:
    snapshot = quote.items_snapshot or {}
    return str(snapshot.get("currency") or settings.REFERENCE_CURRENCY)


async def issue_quote(
    session: AsyncSession, quote: QuoteRequest, body: QuoteIssueBody
) -> QuoteRequest:
    """Freeze the quote: number (kept on a re-issue), lines, totals, validity,
    seller and buyer blocks. Status « quoted ». Flushes, no commit.

    Refused (``quote.line_not_orderable``) when a catalogue line could not be
    ordered: see ``check_lines_orderable``; likewise when the delivery mode
    does not serve the quoted zone."""
    await check_lines_orderable(session, body.lines)
    delivery = await _delivery_snapshot(session, body.delivery)
    currency = quote_currency(quote)
    now = datetime.now(UTC)
    if not quote.quote_number:
        quote.quote_number = await allocate_quote_number(
            session, fiscal_year=fiscal_year_of(now)
        )
    references: dict[uuid.UUID, str] = {}
    for line in body.lines:
        if line.product_id and line.product_id not in references:
            product = await session.get(Product, line.product_id)
            references[line.product_id] = (
                getattr(product, "vendor_part_number", None) or ""
            )
    lines: list[dict[str, Any]] = []
    subtotal = Decimal("0.00")
    for line in body.lines:
        line_total = quantize_amount(line.unit_price * line.quantity, currency)
        subtotal += line_total
        lines.append(
            {
                "product_id": str(line.product_id) if line.product_id else None,
                "product_name": line.product_name,
                "reference": references.get(line.product_id) if line.product_id else "",
                "quantity": line.quantity,
                "unit_price": str(quantize_amount(line.unit_price, currency)),
                "line_total": str(line_total),
                "import_service_level": line.import_service_level,
            }
        )
    shipping = quantize_amount(body.shipping_fee_amount, currency)
    valid_until = body.valid_until or (
        now.date() + timedelta(days=await default_validity_days(session))
    )
    quote.quote_snapshot = {
        "quote_number": quote.quote_number,
        "issued_at": shop_local(now).strftime("%d/%m/%Y"),
        "valid_until": valid_until.strftime("%d/%m/%Y"),
        "currency": currency,
        "seller": await _seller_identity(session),
        "buyer": {
            "name": quote.full_name or "",
            "email": quote.email,
            "phone": quote.phone or "",
            "address": quote.shipping_address or "",
        },
        "lines": lines,
        "shipping_fee_amount": str(shipping),
        "delivery": delivery,
        "subtotal_amount": str(quantize_amount(subtotal, currency)),
        "total_amount": str(quantize_amount(subtotal + shipping, currency)),
        "customer_message": (body.customer_message or "").strip(),
        "accept_url": f"{settings.FRONTEND_HOST.rstrip('/')}/mon-compte?tab=quotes",
    }
    quote.quoted_at = now
    quote.valid_until = valid_until
    quote.status = QuoteRequestStatus.QUOTED.value
    quote.handled_at = None
    quote.handled_by_id = None
    session.add(quote)
    await session.flush()
    return quote


async def send_quote_email(session: AsyncSession, quote: QuoteRequest) -> bool:
    """E-mail the quote to the customer, PDF attached when it can be
    rendered (the text carries the amounts and the link either way)."""
    snapshot = quote.quote_snapshot or {}
    email = render_email(
        "quote_issued",
        full_name=quote.full_name or "client",
        quote_number=quote.quote_number or "",
        valid_until=snapshot.get("valid_until", ""),
        total_amount=snapshot.get("total_amount", ""),
        currency=snapshot.get("currency", ""),
        customer_message=snapshot.get("customer_message", ""),
        accept_url=snapshot.get("accept_url", ""),
        has_account=quote.user_id is not None,
        shop_name=runtime_settings.peek("shop_name"),
    )
    attachments: list[tuple[str, bytes, str]] = []
    try:
        attachments.append(
            (quote_pdf_filename(quote), render_quote_pdf(quote), "application/pdf")
        )
    except PdfRenderingUnavailableError as exc:
        logger.warning("Quote %s e-mailed without PDF: %s", quote.quote_number, exc)
    result = await send_email(
        session,
        recipient=quote.email,
        subject=email.subject,
        text=email.text,
        html=email.html,
        event_type="quote.issued",
        metadata={"quote_request_id": str(quote.id)},
        attachments=attachments or None,
    )
    if not result.delivered:
        logger.warning("Quote %s e-mail failed: %s", quote.quote_number, result.error)
    return bool(result.delivered)


def address_is_proven(user: Any) -> bool:
    """The account holder proved they own its address (sign-up code, reset
    link, taking a guest account over, OAuth). A guest session proves
    nothing: anyone can open one for an address without an account."""
    return bool(getattr(user, "is_verified", False)) and not bool(
        getattr(user, "is_guest", False)
    )


def owns_quote(quote: QuoteRequest, user: Any) -> bool:
    """A quote belongs to its account, or — for a request made before signing
    up — to the account whose address is proven to be the request's."""
    if quote.user_id is not None:
        return bool(quote.user_id == user.id)
    return address_is_proven(user) and (quote.email.lower() == str(user.email).lower())


def check_convertible(quote: QuoteRequest, *, user: Any) -> None:
    """A quote turns into an order only for its customer, while it is
    issued, valid, not converted yet, and made of catalogue products."""
    if not owns_quote(quote, user):
        raise AppError(
            code="quote.not_found",
            status_code=404,
            message="Quote not found.",
            details={"quote_request_id": str(quote.id)},
        )
    details = {"quote_request_id": str(quote.id), "status": quote.status}
    if quote.status != QuoteRequestStatus.QUOTED.value or not quote.quote_snapshot:
        raise AppError(
            code="quote.not_issued",
            status_code=409,
            message="This quote is not (or no longer) available to order.",
            details=details,
        )
    if quote.order_id is not None:
        raise AppError(
            code="quote.already_converted",
            status_code=409,
            message="This quote has already been turned into an order.",
            details={**details, "order_id": str(quote.order_id)},
        )
    if quote.valid_until is not None and quote.valid_until < date.today():
        raise AppError(
            code="quote.expired",
            status_code=409,
            message="This quote has expired.",
            details={**details, "valid_until": quote.valid_until.isoformat()},
        )
    if any(
        not line.get("product_id") for line in quote.quote_snapshot.get("lines", [])
    ):
        raise AppError(
            code="quote.not_orderable",
            status_code=409,
            message="This quote contains items outside the catalogue: please contact us.",
            details=details,
        )


def quoted_prices(quote: QuoteRequest) -> dict[uuid.UUID, tuple[int, Decimal]]:
    """``{product_id: (quantity, unit_price)}`` of an issued quote."""
    out: dict[uuid.UUID, tuple[int, Decimal]] = {}
    for line in (quote.quote_snapshot or {}).get("lines", []):
        if line.get("product_id"):
            pid = uuid.UUID(str(line["product_id"]))
            qty, price = int(line["quantity"]), Decimal(str(line["unit_price"]))
            previous = out.get(pid)
            out[pid] = (qty + previous[0], price) if previous else (qty, price)
    return out


def quoted_levels(quote: QuoteRequest) -> dict[uuid.UUID, str | None]:
    """``{product_id: import mode}`` of an issued quote's lines (the first
    line carrying one wins when a product appears twice)."""
    out: dict[uuid.UUID, str | None] = {}
    for line in (quote.quote_snapshot or {}).get("lines", []):
        if line.get("product_id"):
            pid = uuid.UUID(str(line["product_id"]))
            if out.get(pid) is None:
                out[pid] = line.get("import_service_level") or None
    return out


async def quote_pdf_response(quote: QuoteRequest) -> Response:
    """The issued quote as a PDF download (admin and customer routes)."""
    if not quote.quote_snapshot:
        raise AppError(
            code="quote.not_issued",
            status_code=409,
            message="This quote is not (or no longer) available to order.",
            details={"quote_request_id": str(quote.id)},
        )
    from app.core.i18n import request_locale

    try:
        # The customer downloads it in the language of the interface (R7).
        pdf = await anyio.to_thread.run_sync(
            functools.partial(render_quote_pdf, quote, lang=request_locale())
        )
    except PdfRenderingUnavailableError as exc:
        raise AppError(
            code="quote.pdf.unavailable",
            status_code=503,
            message="PDF rendering is unavailable on this server.",
            details={"reason": str(exc)},
        ) from exc
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{quote_pdf_filename(quote)}"'
        },
    )


__all__ = [
    "QUOTE_VALIDITY_DAYS",
    "QuoteDelivery",
    "QuoteIssueBody",
    "QuoteLine",
    "QuotedDelivery",
    "check_convertible",
    "default_validity_days",
    "check_lines_orderable",
    "issue_quote",
    "order_blocker",
    "proposed_lines",
    "quote_currency",
    "quoted_delivery",
    "quote_pdf_response",
    "quoted_prices",
    "send_quote_email",
]
