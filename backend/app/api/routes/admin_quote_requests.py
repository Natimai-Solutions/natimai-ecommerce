"""Back office of the quote requests (A11).

The launch model chosen is “storefront + quote”: these requests are therefore
the main incoming flow. Until now they only lived as an e-mail to the
support — an inbox is neither a work queue nor a record, and a lost e-mail
took the request with it.

These endpoints give the list, the detail (with the cart frozen at the time of
the request) and the follow-up: who took charge of it, where it stands, why it
was lost.
"""

from __future__ import annotations

import datetime
import uuid
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlmodel import col, or_, select

from app.api.deps import (
    CurrentQuoteReader,
    CurrentQuoteStaff,
    SessionDep,
    module_required,
)
from app.api.pagination import Pagination, pagination
from app.core.config import settings
from app.core.errors import AppError
from app.features.blog.models import BlogPost
from app.features.cart.models.cart import CartItem, LastLegOptionsResponse
from app.features.cart.models.quote_request import (
    CLOSED_QUOTE_STATUSES,
    QuoteContext,
    QuoteRequest,
    QuoteRequestStatus,
)
from app.features.cart.services.line_pricing import get_active_product_or_404
from app.features.cart.services.quote import (
    QUOTE_VALIDITY_DAYS,
    QuoteIssueBody,
    QuoteLine,
    default_validity_days,
    issue_quote,
    order_blocker,
    proposed_lines,
    quote_currency,
    quote_pdf_response,
    send_quote_email,
)
from app.features.messaging.links import (
    notify_guest_of_quote,
    quote_commented,
    quote_email_not_sent,
    quote_issued,
)
from app.features.order.services.checkout_shipping import (
    compute_checkout_declared_value_and_weight,
    destination_chain_for_place,
    price_last_legs,
)
from app.features.product.models.brand import Brand
from app.features.product.models.pack import Pack
from app.features.product.models.product import Product
from app.features.product.services.lead_times import EstimateLine
from app.features.product.services.publication import (
    CUSTOMS_RATE_UNRESOLVED,
    WEIGHT_MISSING,
    price_blockers,
    publication_conditions,
)
from app.features.user.models.user import User
from app.utils.money import quantize_amount

router = APIRouter(
    prefix="/admin/quote-requests",
    tags=["admin-quote-requests"],
    dependencies=[Depends(module_required("quotes"))],
)


class AdminQuoteRequestListItem(BaseModel):
    """A row of the list of quote requests."""

    quote_request_id: uuid.UUID
    created_at: datetime.datetime | None = None
    email: str
    full_name: str | None = None
    phone: str | None = None
    status: str
    #: Faux pour un visiteur non connecté — utile pour prioriser le rappel.
    is_registered_customer: bool
    item_count: int
    currency: str | None = None
    subtotal_amount: str | None = None
    handled_at: datetime.datetime | None = None
    quote_number: str | None = None
    #: Where the request was made from: ``cart``, ``brand``, ``product``,
    #: ``pack``, ``article`` — and, for a page, what it was about (its id and name).
    context_type: str = QuoteContext.CART.value
    context_id: uuid.UUID | None = None
    context_name: str | None = None
    #: The storefront page the request was made from (``/marque/<slug>``,
    #: ``/produit/<id>``, ``/configuration/<slug>``, ``/conseils/<slug>``),
    #: absolute; ``None`` for the cart or a page without an address.
    context_url: str | None = None


#: What a quote line's article lacks for the delivery and customs to be
#: computed: the quote sets its price, the shipment still needs them.
LOGISTICS_BLOCKERS = (WEIGHT_MISSING, CUSTOMS_RATE_UNRESOLVED)


class ProposedQuoteLine(QuoteLine):
    """A line offered for the issue, with what its article lacks."""

    #: ``weight_missing``, ``customs_rate_unresolved``: to check before
    #: quoting the delivery and the customs (an article sold on quote may be
    #: published without them, decision of 01/12/2026).
    logistics_warnings: list[str] = Field(default_factory=list)
    #: Why the catalogue line could not be ordered once the quote is accepted
    #: (``cart.product.has_variants``: choose a variant; ``…not_found``,
    #: ``…not_purchasable``): the quote cannot be issued with it.
    order_blocker: str | None = None


class AdminQuoteRequestDetail(AdminQuoteRequestListItem):
    """The detail, with the cart frozen at the time of the request and, once
    issued, the quote itself (number, validity, agreed lines)."""

    shipping_address: str | None = None
    notes: str | None = None
    admin_comment: str | None = None
    items: list[dict[str, str | None]] = Field(default_factory=list)
    quote_number: str | None = None
    quoted_at: datetime.datetime | None = None
    valid_until: datetime.date | None = None
    order_id: uuid.UUID | None = None
    quote_snapshot: dict[str, Any] | None = None
    #: Lignes pré-remplies pour l'émission : celles du devis émis, sinon le
    #: panier de la demande.
    proposed_lines: list[ProposedQuoteLine] = Field(default_factory=list)
    #: Validity given when « valid until » is left empty (setting
    #: ``quote_validity_days``).
    default_validity_days: int = QUOTE_VALIDITY_DAYS
    #: Zone of the address the customer asked a delivery to, when known: the
    #: starting point of the quote's delivery.
    destination_place_id: uuid.UUID | None = None


class QuoteRequestUpdateBody(BaseModel):
    """Update of the follow-up. The two fields are independent."""

    status: QuoteRequestStatus | None = None
    admin_comment: str | None = Field(default=None, max_length=2000)


def _snapshot(quote: QuoteRequest) -> dict[str, object]:
    return quote.items_snapshot or {}


class ContextRef(BaseModel):
    """What a page request is about: its name and storefront address."""

    name: str
    url: str | None = None


def _storefront(path: str) -> str:
    return f"{settings.FRONTEND_HOST.rstrip('/')}{path}"


async def context_names(
    session: SessionDep, quotes: list[QuoteRequest]
) -> dict[uuid.UUID, ContextRef]:
    """``context_id → (name, storefront url)`` of the brands, products,
    configurations and articles the requests were made from (one query per
    kind)."""
    wanted: dict[str, set[uuid.UUID]] = {}
    for quote in quotes:
        context_id = getattr(quote, "context_id", None)
        if context_id is not None:
            wanted.setdefault(quote.context_type, set()).add(context_id)
    refs: dict[uuid.UUID, ContextRef] = {}
    for kind, ids in wanted.items():
        if kind == QuoteContext.BRAND.value:
            brands = await session.exec(
                select(Brand.id, Brand.name, Brand.slug).where(col(Brand.id).in_(ids))
            )
            for brand_id, name, slug in brands.all():
                url = _storefront(f"/marque/{slug}") if slug else None
                refs[brand_id] = ContextRef(name=name, url=url)
        elif kind == QuoteContext.PRODUCT.value:
            products = await session.exec(
                select(Product.id, Product.name).where(col(Product.id).in_(ids))
            )
            for product_id, name in products.all():
                url = _storefront(f"/produit/{product_id}")
                refs[product_id] = ContextRef(name=name, url=url)
        elif kind == QuoteContext.PACK.value:
            packs = await session.exec(
                select(Pack.id, Pack.name, Pack.slug).where(col(Pack.id).in_(ids))
            )
            for pack_id, name, slug in packs.all():
                url = _storefront(f"/configuration/{slug}")
                refs[pack_id] = ContextRef(name=name, url=url)
        elif kind == QuoteContext.ARTICLE.value:
            posts = await session.exec(
                select(BlogPost.id, BlogPost.title, BlogPost.slug).where(
                    col(BlogPost.id).in_(ids)
                )
            )
            for post_id, title, slug in posts.all():
                url = _storefront(f"/conseils/{slug}")
                refs[post_id] = ContextRef(name=title, url=url)
    return refs


def _to_list_item(
    quote: QuoteRequest, names: dict[uuid.UUID, ContextRef] | None = None
) -> AdminQuoteRequestListItem:
    snapshot = _snapshot(quote)
    items = snapshot.get("items")
    # Read loosely: tests build requests without the page context.
    context_id: uuid.UUID | None = getattr(quote, "context_id", None)
    ref = (names or {}).get(context_id) if context_id is not None else None
    return AdminQuoteRequestListItem(
        quote_request_id=quote.id,
        created_at=quote.created_at,
        email=quote.email,
        full_name=quote.full_name,
        phone=quote.phone,
        status=quote.status,
        is_registered_customer=quote.user_id is not None,
        item_count=len(items) if isinstance(items, list) else 0,
        currency=str(snapshot.get("currency")) if snapshot.get("currency") else None,
        subtotal_amount=(
            str(snapshot.get("subtotal_amount"))
            if snapshot.get("subtotal_amount")
            else None
        ),
        handled_at=quote.handled_at,
        quote_number=getattr(quote, "quote_number", None),
        context_type=getattr(quote, "context_type", None) or QuoteContext.CART.value,
        context_id=context_id,
        context_name=ref.name if ref else None,
        context_url=ref.url if ref else None,
    )


def _destination(snapshot: dict[str, object]) -> uuid.UUID | None:
    value = snapshot.get("destination_place_id")
    return uuid.UUID(str(value)) if value else None


def _to_detail(
    quote: QuoteRequest, names: dict[uuid.UUID, ContextRef] | None = None
) -> AdminQuoteRequestDetail:
    snapshot = _snapshot(quote)
    raw_items = snapshot.get("items")
    issued = getattr(quote, "quote_snapshot", None) or None
    proposed = (
        [
            ProposedQuoteLine(
                product_id=line.get("product_id") or None,
                product_name=str(line.get("product_name") or "Article"),
                quantity=int(line.get("quantity") or 1),
                unit_price=Decimal(str(line.get("unit_price") or 0)),
                import_service_level=line.get("import_service_level") or None,
            )
            for line in issued.get("lines", [])
        ]
        if issued
        else [ProposedQuoteLine(**line.model_dump()) for line in proposed_lines(quote)]
    )
    return AdminQuoteRequestDetail(
        **_to_list_item(quote, names).model_dump(),
        shipping_address=quote.shipping_address,
        notes=quote.notes,
        admin_comment=quote.admin_comment,
        items=list(raw_items) if isinstance(raw_items, list) else [],
        quoted_at=getattr(quote, "quoted_at", None),
        valid_until=getattr(quote, "valid_until", None),
        order_id=getattr(quote, "order_id", None),
        quote_snapshot=issued,
        proposed_lines=proposed,
        destination_place_id=_destination(snapshot),
    )


async def _detail(session: SessionDep, quote: QuoteRequest) -> AdminQuoteRequestDetail:
    detail = _to_detail(quote, await context_names(session, [quote]))
    for line in detail.proposed_lines:
        line.logistics_warnings = await logistics_warnings(session, line.product_id)
        if line.product_id is not None:
            line.order_blocker = await order_blocker(session, line.product_id)
    detail.default_validity_days = await default_validity_days(session)
    return detail


async def logistics_warnings(
    session: SessionDep, product_id: uuid.UUID | None
) -> list[str]:
    """What the article lacks for its delivery and customs to be computed."""
    if product_id is None:
        return []
    product = await session.get(Product, product_id)
    if product is None:
        return []
    return [
        reason
        for reason in await price_blockers(session, product)
        if reason in LOGISTICS_BLOCKERS
    ]


async def _read_quote(session: SessionDep, quote_id: uuid.UUID) -> QuoteRequest:
    quote = await session.get(QuoteRequest, quote_id)
    if quote is None:
        raise AppError(
            code="quote_request.not_found",
            status_code=404,
            message="Quote request not found.",
            details={"quote_request_id": str(quote_id)},
        )
    return quote


@router.get("", response_model=list[AdminQuoteRequestListItem])
async def list_quote_requests(
    session: SessionDep,
    _admin: CurrentQuoteReader,
    page: Annotated[Pagination, Depends(pagination(default=100, maximum=500))],
    status: QuoteRequestStatus | None = None,
    search: str | None = None,
    open_only: bool = False,
    context_type: QuoteContext | None = None,
) -> list[AdminQuoteRequestListItem]:
    """List the requests, most recent first.

    ``open_only`` hides the closed requests: it is the daily working view,
    where a handled request no longer has to clutter the queue.
    ``search`` looks in the e-mail and the name, case-insensitively.
    """
    statement = select(QuoteRequest)
    if status is not None:
        statement = statement.where(col(QuoteRequest.status) == status.value)
    if context_type is not None:
        statement = statement.where(
            col(QuoteRequest.context_type) == context_type.value
        )
    if open_only:
        statement = statement.where(
            col(QuoteRequest.status).notin_([s.value for s in CLOSED_QUOTE_STATUSES])
        )
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        statement = statement.where(
            or_(
                col(QuoteRequest.email).ilike(pattern),
                col(QuoteRequest.full_name).ilike(pattern),
            )
        )
    statement = statement.order_by(
        col(QuoteRequest.created_at).desc(), col(QuoteRequest.id)
    )
    quotes = list((await session.exec(page.apply(statement))).all())
    names = await context_names(session, quotes)
    return [_to_list_item(quote, names) for quote in quotes]


class QuoteCatalogueItem(BaseModel):
    """An article the admin may put on a quote: orderable once accepted, at
    the price the requester would pay today (the starting point)."""

    product_id: uuid.UUID
    name: str
    reference: str | None = None
    image_url: str | None = None
    unit_price: Decimal
    sale_mode: str


#: Candidates read per batch for a catalogue search before the orderable ones
#: are kept; batches follow until ``limit`` are found or the matches run out.
_CATALOGUE_CANDIDATES = 60
#: Batches read at most (a search matching thousands of unorderable rows
#: stops there).
_CATALOGUE_BATCHES = 10


@router.get("/{quote_id}/catalogue", response_model=list[QuoteCatalogueItem])
async def search_quote_catalogue(
    quote_id: uuid.UUID,
    session: SessionDep,
    _admin: CurrentQuoteStaff,
    search: Annotated[str, Query(min_length=2, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[QuoteCatalogueItem]:
    """Search the articles a quote line may name: active, not archived, and
    orderable as they stand (a chosen variant, not a parent; nothing that
    blocks its publication) — what the accepted quote puts back in the cart.
    Priced for the request's account (its group's price) when it has one,
    else at the reference price."""
    quote = await _read_quote(session, quote_id)
    requester = (
        await session.get(User, quote.user_id) if quote.user_id is not None else None
    )
    currency = quote_currency(quote)
    pattern = f"%{search.strip()}%"
    statement = (
        select(col(Product.id))
        .where(
            col(Product.is_active).is_(True),
            col(Product.is_admin_active).is_(True),
            or_(
                col(Product.has_variants).is_(False),
                col(Product.variants_optional).is_(True),
            ),
            # The publication checks SQL can make (draft, price inputs):
            # the batches below then hold few rows the cart would refuse.
            *publication_conditions(),
            or_(
                col(Product.name).ilike(pattern),
                col(Product.vendor_part_number).ilike(pattern),
                col(Product.supplier_sku).ilike(pattern),
            ),
        )
        .order_by(col(Product.name), col(Product.id))
    )
    found: list[QuoteCatalogueItem] = []
    for batch in range(_CATALOGUE_BATCHES):
        candidate_ids = list(
            (
                await session.exec(
                    statement.offset(batch * _CATALOGUE_CANDIDATES).limit(
                        _CATALOGUE_CANDIDATES
                    )
                )
            ).all()
        )
        for candidate_id in candidate_ids:
            try:
                product = await get_active_product_or_404(
                    session,
                    product_id=candidate_id,
                    user=requester,
                    allow_quote_only=True,
                )
            except AppError:
                continue  # not orderable as it stands (currency rate…)
            found.append(
                QuoteCatalogueItem(
                    product_id=product.id,
                    name=product.name,
                    reference=product.vendor_part_number or product.supplier_sku,
                    image_url=product.image_url or product.supplier_image_url,
                    unit_price=quantize_amount(
                        Decimal(str(product.base_price or 0)), currency
                    ),
                    sale_mode=str(
                        getattr(product.sale_mode, "value", product.sale_mode)
                    ),
                )
            )
            if len(found) >= limit:
                return found
        if len(candidate_ids) < _CATALOGUE_CANDIDATES:
            break
    return found


@router.get("/{quote_id}", response_model=AdminQuoteRequestDetail)
async def get_quote_request(
    quote_id: uuid.UUID,
    session: SessionDep,
    _admin: CurrentQuoteReader,
) -> AdminQuoteRequestDetail:
    """The detail of a request, frozen cart included."""
    return await _detail(session, await _read_quote(session, quote_id))


@router.patch("/{quote_id}", response_model=AdminQuoteRequestDetail)
async def update_quote_request(
    quote_id: uuid.UUID,
    body: QuoteRequestUpdateBody,
    session: SessionDep,
    admin: CurrentQuoteStaff,
) -> AdminQuoteRequestDetail:
    """Move the follow-up of a request forward.

    The content of the request (contact, frozen cart, customer's message) can
    never be edited: it is what the customer actually sent.
    """
    quote = await _read_quote(session, quote_id)

    if body.status is not None:
        quote.status = body.status.value
        # `handled_at` marque la clôture, pas la dernière modification : une
        # demande rouverte doit repartir sans date de traitement.
        if body.status in CLOSED_QUOTE_STATUSES:
            quote.handled_at = datetime.datetime.now(datetime.UTC)
            quote.handled_by_id = admin.id
        else:
            quote.handled_at = None
            quote.handled_by_id = None

    if body.admin_comment is not None:
        comment = body.admin_comment.strip() or None
        if comment and comment != quote.admin_comment:
            # Internal: written in the quote's conversation as a note (MSG5).
            await quote_commented(session, quote, staff=admin, comment=comment)
        quote.admin_comment = comment

    session.add(quote)
    await session.commit()
    await session.refresh(quote)
    return await _detail(session, quote)


class QuoteDeliveryOptionsBody(BaseModel):
    """The quote being written: what ships, and where."""

    lines: list[QuoteLine] = Field(min_length=1)
    place_id: uuid.UUID | None = None


@router.post("/{quote_id}/delivery-options", response_model=LastLegOptionsResponse)
async def quote_delivery_options(
    quote_id: uuid.UUID,
    body: QuoteDeliveryOptionsBody,
    session: SessionDep,
    _admin: CurrentQuoteStaff,
) -> LastLegOptionsResponse:
    """The delivery modes serving a zone, priced for the quote's lines at
    their quoted prices as the checkout would: the starting point of the
    quote's delivery fee (declaration fee apart). A free line, which has no
    weight, is left out. Writes nothing."""
    quote = await _read_quote(session, quote_id)
    lines: list[EstimateLine] = []
    items: list[CartItem] = []
    products: dict[uuid.UUID, Product] = {}
    for line in body.lines:
        product = (
            await session.get(Product, line.product_id) if line.product_id else None
        )
        if product is None:
            continue
        products[product.id] = product
        items.append(
            # Never saved: only the lines' weight and value are read.
            CartItem(
                cart_id=quote.id,
                product_id=product.id,
                quantity=line.quantity,
                unit_price=line.unit_price,
            )
        )
        lines.append(
            EstimateLine(
                product=product,
                quantity=line.quantity,
                service_level=line.import_service_level,
            )
        )
    declared_value, total_weight_kg = compute_checkout_declared_value_and_weight(
        items=items, products_by_id=products
    )
    return await price_last_legs(
        session,
        lines=lines,
        declared_value=declared_value,
        total_weight_kg=total_weight_kg,
        currency=quote_currency(quote),
        destination_chain=await destination_chain_for_place(session, body.place_id),
    )


class QuoteIssueResponse(AdminQuoteRequestDetail):
    """The detail after issuing, with the fate of the e-mail to the customer."""

    email_sent: bool = False


@router.post("/{quote_id}/issue", response_model=QuoteIssueResponse)
async def issue_quote_request(
    quote_id: uuid.UUID,
    body: QuoteIssueBody,
    session: SessionDep,
    admin: CurrentQuoteStaff,
) -> QuoteIssueResponse:
    """Issue (or re-issue) the quote: lines at the agreed price, delivery,
    validity, message; DEV number allocated the first time; PDF sent to the
    customer by e-mail when ``send_email`` is true."""
    quote = await _read_quote(session, quote_id)
    if quote.order_id is not None:
        raise AppError(
            code="quote.already_converted",
            status_code=409,
            message="This quote has already been turned into an order.",
            details={
                "quote_request_id": str(quote_id),
                "order_id": str(quote.order_id),
            },
        )
    await issue_quote(session, quote, body)
    await quote_issued(session, quote, staff=admin, emailed=body.send_email)
    await session.commit()
    quote = await _read_quote(session, quote_id)
    sent = await send_quote_email(session, quote) if body.send_email else False
    if body.send_email and not sent:
        # The e-mail did not leave: the messaging notice is owed again.
        await quote_email_not_sent(session, quote)
        await session.commit()
    if not sent:
        # A visitor has no account where « a reply is waiting » would show.
        await notify_guest_of_quote(session, quote)
        quote = await _read_quote(session, quote_id)
    return QuoteIssueResponse(
        **(await _detail(session, quote)).model_dump(), email_sent=sent
    )


@router.get("/{quote_id}/pdf")
async def download_quote_pdf(
    quote_id: uuid.UUID, session: SessionDep, _admin: CurrentQuoteReader
) -> Response:
    """The PDF of the issued quote."""
    quote = await _read_quote(session, quote_id)
    return await quote_pdf_response(quote)
