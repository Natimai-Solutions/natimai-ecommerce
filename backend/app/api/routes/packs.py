"""Configurations (« packs », lot D1 of the brand and quote chantier): the
storefront page ``/configuration/<slug>``, the lists shown on a brand page
and a product page, and the admin « Configurations » screen.

A configuration is a list of catalogue products with quantities; see
``features/product/models/pack.py`` and ``services/packs.py``.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, exists, not_, or_
from sqlalchemy.orm import aliased
from sqlmodel import col, func, select

from app.api.deps import (
    CurrentEditorialStaff,
    CurrentSuperUser,
    CurrentUserOptional,
    SessionDep,
)
from app.api.routes.brand_pages import BrandLogo, _media_image
from app.api.routes.cart import _get_active_product_or_404
from app.api.routes.media import request_origin
from app.core.config import reference_currency
from app.core.content_i18n import (
    PACK_FIELDS,
    PACK_ITEM_FIELDS,
    InvalidTranslations,
    clean_translations,
    translated_values,
)
from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.core.html_clean import clean_html, clean_html_translations
from app.core.i18n import request_locale
from app.core.rate_limit import rate_limited
from app.features.cart.models.cart import CheckoutPackDiscount
from app.features.media.models import MediaAsset
from app.features.media.service import public_base_url
from app.features.product.models.brand import Brand
from app.features.product.models.pack import Pack, PackItem
from app.features.product.models.product import Product, ProductPublic
from app.features.product.services import brands as brand_service
from app.features.product.services.pack_discounts import cart_pack_discounts
from app.features.product.services.packs import (
    component_shown_condition,
    needs_variant,
    pack_items,
    pack_state,
    variant_label,
)
from app.features.product.services.publication import price_blockers
from app.features.product.services.sale_mode import effective_rules, is_quote

router = APIRouter(prefix="/packs", tags=["pack"])
admin_router = APIRouter(prefix="/admin/packs", tags=["admin-pack"])


# ------------------------------------------------------------------ schemas


class PackSummaryPublic(BaseModel):
    """A configuration on a card (brand page, product page, list)."""

    id: uuid.UUID
    name: str
    slug: str
    summary: str | None = None
    image: BrandLogo | None = None
    #: Sum of the required components at the visitor's prices; None when a
    #: component is missing, unpriced or its price hidden.
    price_from: Decimal | None = None
    available: bool = False
    on_quote: bool = False
    item_count: int = 0
    #: D2: off the required components when bought whole (0: none).
    discount_pct: Decimal = Decimal("0")
    #: Days to the customer: the longest of the required components, as
    #: their product pages count it (None: unknown).
    lead_days: int | None = None
    #: Listed by ``product_id`` through one of its variants: the variant
    #: (the product page preselects it) and its option values (« 8 Go »).
    variant_id: uuid.UUID | None = None
    variant_label: str | None = None


class PackLinePublic(BaseModel):
    product: ProductPublic
    quantity: int
    is_optional: bool
    note: str | None = None
    #: Can go in a cart from this page; otherwise (sold on quote, price
    #: hidden, a variant to choose) it goes through a quote request.
    buyable: bool = True
    #: A variant component: its parent, whose product page sells it (the
    #: link preselects the variant), and the parent's name.
    parent_id: uuid.UUID | None = None
    parent_name: str | None = None


class PackPagePublic(PackSummaryPublic):
    description: str | None = None
    brand_name: str | None = None
    brand_slug: str | None = None
    #: Every required component is shown by the catalogue.
    complete: bool = False
    lines: list[PackLinePublic] = []


class CartCheckLine(BaseModel):
    product_id: uuid.UUID
    quantity: int = Field(ge=1, le=9999)
    import_service_level: str | None = Field(default=None, max_length=50)


class CartCheckRequest(BaseModel):
    """A cart's lines (the storefront's, a visitor's included)."""

    items: list[CartCheckLine] = Field(default_factory=list, max_length=200)


class CartCheckResponse(BaseModel):
    """The configurations the cart holds whole and what they take off (D2):
    an estimate for the cart page; the checkout computes the real one."""

    currency: str
    amount: Decimal = Decimal("0.00")
    packs: list[CheckoutPackDiscount] = []


class PackSitemapEntry(BaseModel):
    slug: str
    modify_at: str | None = None


#: Why a component keeps its configuration from being bought directly:
#: ``hidden`` (the storefront no longer shows it), ``on_quote`` (sold on quote:
#: the whole configuration goes on quote), ``no_price`` (its price cannot be
#: computed: the configuration has no price), ``variants`` (a parent whose
#: variant must be chosen: the cart refuses it).
PackItemIssue = Literal["hidden", "on_quote", "no_price", "variants"]


class AdminPackItem(BaseModel):
    product_id: uuid.UUID
    product_name: str
    supplier_sku: str | None = None
    #: A variant: its parent's name and its option values (the screen shows
    #: « Parent — 8 Go (déclinaison) »).
    parent_name: str | None = None
    variant_options: dict[str, str] | None = None
    #: The storefront shows it (otherwise the configuration is unavailable).
    visible: bool
    #: What keeps it from being bought directly (None: nothing).
    issue: PackItemIssue | None = None
    quantity: int
    is_optional: bool
    note: str | None = None
    translations: dict[str, dict[str, Any]] = {}


class AdminPack(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    summary: str | None = None
    description: str | None = None
    media_id: uuid.UUID | None = None
    image: BrandLogo | None = None
    brand_id: uuid.UUID | None = None
    brand_name: str | None = None
    is_published: bool
    position: int
    discount_pct: Decimal = Decimal("0")
    translations: dict[str, dict[str, Any]] = {}
    items: list[AdminPackItem] = []
    #: Required components the storefront no longer shows.
    hidden_count: int = 0
    #: Required components with an ``issue`` (hidden ones included): the
    #: configuration cannot be bought directly while there is one.
    blocked_count: int = 0


class PackProductChoice(BaseModel):
    """A product the admin can add to a configuration, variants included."""

    id: uuid.UUID
    name: str
    supplier_sku: str | None = None
    is_active: bool
    parent_id: uuid.UUID | None = None
    parent_name: str | None = None
    variant_options: dict[str, str] | None = None


class PackItemWrite(BaseModel):
    product_id: uuid.UUID
    quantity: int = Field(default=1, ge=1, le=999)
    is_optional: bool = False
    note: str | None = Field(default=None, max_length=160)
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)


class PackWrite(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str | None = Field(default=None, max_length=120)
    summary: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=20000)
    media_id: uuid.UUID | None = None
    brand_id: uuid.UUID | None = None
    is_published: bool = False
    position: int = Field(default=0, ge=0, le=9999)
    #: D2: taken off the required components when the cart holds them all.
    discount_pct: Decimal = Field(default=Decimal("0"), ge=0, le=50, decimal_places=2)
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)
    items: list[PackItemWrite] = Field(default_factory=list, max_length=40)


# --------------------------------------------------------------- helpers


def _not_found() -> AppError:
    return AppError(
        code="pack.not_found", status_code=404, message="Configuration not found."
    )


def _texts(pack: Pack) -> dict[str, str]:
    return translated_values(pack.translations, PACK_FIELDS, request_locale())


async def _summary(
    session: SessionDep, pack: Pack, customer: Any, base_url: str
) -> tuple[PackSummaryPublic, Any]:
    state = await pack_state(session, pack, customer=customer)
    texts = _texts(pack)
    summary = PackSummaryPublic(
        id=pack.id,
        name=texts.get("name") or pack.name,
        slug=pack.slug,
        summary=texts.get("summary") or pack.summary,
        image=await _media_image(session, pack.media_id, base_url),
        price_from=state.price_from,
        available=state.available,
        on_quote=state.on_quote,
        item_count=len([line for line in state.lines if line.product is not None]),
        discount_pct=Decimal(str(pack.discount_pct or 0)),
        lead_days=state.lead_days,
    )
    return summary, state


# ------------------------------------------------------------ storefront


@router.get("", response_model=list[PackSummaryPublic], summary="Configurations")
async def list_packs(
    request: Request,
    response: Response,
    session: SessionDep,
    current_user: CurrentUserOptional,
    brand_id: uuid.UUID | None = None,
    product_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=48)] = 12,
    ids: Annotated[list[uuid.UUID] | None, Query(max_length=24)] = None,
) -> list[PackSummaryPublic]:
    """Published configurations — of a brand, containing a product, or among
    ``ids`` (in that order: the configurations a blog article cites)."""
    query = select(Pack).where(col(Pack.is_published).is_(True))
    if ids:
        query = query.where(col(Pack.id).in_(ids))
    if brand_id is not None:
        query = query.where(col(Pack.brand_id) == brand_id)
    matched: set[uuid.UUID] = set()
    if product_id is not None:
        # The product itself, or one of its variants (« version 8 Go »).
        matched = {product_id} | set(
            (
                await session.exec(
                    select(Product.id).where(
                        col(Product.parent_product_id) == product_id
                    )
                )
            ).all()
        )
        # Through a component the storefront shows, in SQL so that a
        # configuration holding only a hidden variant takes no LIMIT slot.
        shown_matched = select(col(Product.id)).where(
            col(Product.id).in_(matched), component_shown_condition()
        )
        query = query.where(
            col(Pack.id).in_(
                select(col(PackItem.pack_id)).where(
                    col(PackItem.product_id).in_(shown_matched)
                )
            )
        )
    packs = list(
        (
            await session.exec(
                query.order_by(col(Pack.position), func.lower(col(Pack.name))).limit(
                    limit
                )
            )
        ).all()
    )
    if ids:
        order = {pack_id: n for n, pack_id in enumerate(ids)}
        packs.sort(key=lambda p: order.get(p.id, len(order)))
    if current_user is not None:
        response.headers["Cache-Control"] = "no-store"
    base_url = public_base_url(request_origin(request))
    out: list[PackSummaryPublic] = []
    for pack in packs:
        summary, state = await _summary(session, pack, current_user, base_url)
        if not state.lines:
            continue
        if product_id is not None:
            # Only through a component the storefront shows: the product
            # itself first, else its first variant shown.
            shown = [
                line.product
                for line in state.lines
                if line.product is not None and line.item.product_id in matched
            ]
            if not shown:
                continue
            if not any(p.id == product_id for p in shown):
                summary.variant_id = shown[0].id
                summary.variant_label = (
                    variant_label(shown[0].variant_options) or shown[0].name
                )
        out.append(summary)
    return out


@router.get("/page/{slug}", response_model=PackPagePublic, summary="Configuration page")
async def get_pack_page(
    slug: str,
    request: Request,
    response: Response,
    session: SessionDep,
    current_user: CurrentUserOptional,
) -> PackPagePublic:
    pack = (
        await session.exec(select(Pack).where(col(Pack.slug) == slug.lower()))
    ).first()
    if pack is None or not pack.is_published:
        raise _not_found()
    if current_user is not None:
        response.headers["Cache-Control"] = "no-store"
    base_url = public_base_url(request_origin(request))
    summary, state = await _summary(session, pack, current_user, base_url)
    brand = await session.get(Brand, pack.brand_id) if pack.brand_id else None
    shown_brand = brand is not None and brand.is_validated and brand.is_active
    locale = request_locale()
    lines: list[PackLinePublic] = []
    for line in state.lines:
        if line.product is None:
            continue
        notes = translated_values(line.item.translations, PACK_ITEM_FIELDS, locale)
        lines.append(
            PackLinePublic(
                product=line.product,
                quantity=line.item.quantity,
                is_optional=line.item.is_optional,
                note=notes.get("note") or line.item.note,
                buyable=line.buyable,
                parent_id=line.parent_id,
                parent_name=line.parent_name,
            )
        )
    return PackPagePublic(
        **summary.model_dump(),
        description=_texts(pack).get("description") or pack.description,
        brand_name=brand.name if brand is not None and shown_brand else None,
        brand_slug=brand.slug if brand is not None and shown_brand else None,
        complete=state.complete,
        lines=lines,
    )


@router.post(
    "/cart-check",
    response_model=CartCheckResponse,
    summary="Configurations a cart holds whole",
    dependencies=[
        Depends(rate_limited("pack_cart_check", limit=120, window_seconds=60))
    ],
)
async def check_cart_packs(
    body: CartCheckRequest, session: SessionDep, current_user: CurrentUserOptional
) -> CartCheckResponse:
    """Price the lines for who asks and find the complete configurations.
    A line the catalogue does not sell is left out (the cart says why)."""
    currency = reference_currency()
    lines: list[SimpleNamespace] = []
    for index, line in enumerate(body.items):
        try:
            product = await _get_active_product_or_404(
                session,
                product_id=line.product_id,
                user=current_user,
                service_level=line.import_service_level,
            )
        except AppError:
            continue
        lines.append(
            SimpleNamespace(
                id=uuid.UUID(int=index + 1),
                product_id=line.product_id,
                quantity=line.quantity,
                unit_price=Decimal(str(product.base_price or 0)),
            )
        )
    found = await cart_pack_discounts(session, lines, currency)
    return CartCheckResponse(
        currency=currency,
        amount=found.amount,
        packs=[
            CheckoutPackDiscount(
                pack_id=p.pack_id,
                name=p.name,
                slug=p.slug,
                times=p.times,
                discount_pct=p.discount_pct,
                amount=p.amount,
            )
            for p in found.packs
        ],
    )


@router.get(
    "/sitemap", response_model=list[PackSitemapEntry], summary="Configuration pages"
)
async def pack_sitemap(session: SessionDep) -> list[PackSitemapEntry]:
    """The published configurations whose required components the storefront
    all shows: one with a hidden component is unavailable, not worth indexing."""
    required = and_(
        col(PackItem.pack_id) == col(Pack.id), col(PackItem.is_optional).is_(False)
    )
    shown = select(col(Product.id)).where(component_shown_condition())
    packs = (
        await session.exec(
            select(Pack)
            .where(
                col(Pack.is_published).is_(True),
                exists().where(required),
                not_(exists().where(required, col(PackItem.product_id).not_in(shown))),
            )
            .order_by(col(Pack.slug))
        )
    ).all()
    return [
        PackSitemapEntry(
            slug=p.slug,
            modify_at=(p.modify_at or p.created_at).isoformat()
            if (p.modify_at or p.created_at)
            else None,
        )
        for p in packs
    ]


# ------------------------------------------------------------------ admin


async def _admin_view(session: SessionDep, pack: Pack, base_url: str) -> AdminPack:
    items = await pack_items(session, pack.id)
    ids = [i.product_id for i in items]
    products: dict[uuid.UUID, Product] = {}
    visible: set[uuid.UUID] = set()
    if ids:
        products = {
            p.id: p
            for p in (
                await session.exec(select(Product).where(col(Product.id).in_(ids)))
            ).all()
        }
        visible = set(
            (
                await session.exec(
                    select(Product.id).where(
                        col(Product.id).in_(ids), component_shown_condition()
                    )
                )
            ).all()
        )
    parent_names = await _parent_names(session, list(products.values()))
    brand = await session.get(Brand, pack.brand_id) if pack.brand_id else None
    issues = await _issues(session, list(products.values()), visible)
    rows = [
        AdminPackItem(
            product_id=item.product_id,
            product_name=products[item.product_id].name,
            supplier_sku=products[item.product_id].supplier_sku,
            parent_name=parent_names.get(item.product_id),
            variant_options=products[item.product_id].variant_options
            if products[item.product_id].parent_product_id is not None
            else None,
            visible=item.product_id in visible,
            issue=issues.get(item.product_id),
            quantity=item.quantity,
            is_optional=item.is_optional,
            note=item.note,
            translations=item.translations or {},
        )
        for item in items
        if item.product_id in products
    ]
    return AdminPack(
        id=pack.id,
        name=pack.name,
        slug=pack.slug,
        summary=pack.summary,
        description=pack.description,
        media_id=pack.media_id,
        image=await _media_image(session, pack.media_id, base_url),
        brand_id=pack.brand_id,
        brand_name=brand.name if brand is not None else None,
        is_published=pack.is_published,
        position=pack.position,
        discount_pct=Decimal(str(pack.discount_pct or 0)),
        translations=pack.translations or {},
        items=rows,
        hidden_count=len([r for r in rows if not r.visible and not r.is_optional]),
        blocked_count=len([r for r in rows if r.issue and not r.is_optional]),
    )


async def _parent_names(
    session: SessionDep, products: list[Product]
) -> dict[uuid.UUID, str]:
    """``variant id → its parent's name`` (source language)."""
    parent_ids = {p.parent_product_id for p in products if p.parent_product_id}
    if not parent_ids:
        return {}
    names = dict(
        (
            await session.exec(
                select(Product.id, Product.name).where(col(Product.id).in_(parent_ids))
            )
        ).all()
    )
    return {
        p.id: names[p.parent_product_id]
        for p in products
        if p.parent_product_id is not None and p.parent_product_id in names
    }


async def _issues(
    session: SessionDep, products: list[Product], visible: set[uuid.UUID]
) -> dict[uuid.UUID, PackItemIssue]:
    """``product id → issue`` of the components that keep a configuration
    from being bought directly (see ``PackItemIssue``), the first that applies."""
    out: dict[uuid.UUID, PackItemIssue] = {}
    rules = await effective_rules(session, products) if products else {}
    for product in products:
        if product.id not in visible:
            out[product.id] = "hidden"
        elif needs_variant(product):
            out[product.id] = "variants"
        elif product.id in rules and is_quote(rules[product.id]):
            out[product.id] = "on_quote"
        elif await price_blockers(session, product):
            out[product.id] = "no_price"
    return out


@admin_router.get(
    "/products",
    response_model=list[PackProductChoice],
    summary="Products to add to a configuration",
)
async def admin_pack_products(
    session: SessionDep,
    _admin: CurrentEditorialStaff,
    search: Annotated[str, Query(min_length=2, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[PackProductChoice]:
    """Products and variants matching ``search`` (name, reference, or a
    variant's parent's name), parents before their variants. Read-only, also
    open to the blog's editorial roles (the products an article cites)."""
    parent = aliased(Product, name="pack_choice_parent")
    pattern = f"%{search.strip()}%"
    rows = (
        await session.exec(
            select(Product, parent.name)
            .outerjoin(parent, col(parent.id) == col(Product.parent_product_id))
            .where(
                or_(
                    col(Product.name).ilike(pattern),
                    col(Product.supplier_sku).ilike(pattern),
                    col(Product.vendor_part_number).ilike(pattern),
                    col(parent.name).ilike(pattern),
                ),
                col(Product.gift_card_amount).is_(None),
            )
            .order_by(
                func.lower(func.coalesce(col(parent.name), col(Product.name))),
                col(Product.parent_product_id).is_not(None),
                func.lower(col(Product.name)),
            )
            .limit(limit)
        )
    ).all()
    return [
        PackProductChoice(
            id=product.id,
            name=product.name,
            supplier_sku=product.supplier_sku,
            is_active=bool(product.is_active and product.is_admin_active),
            parent_id=product.parent_product_id,
            parent_name=parent_name if product.parent_product_id else None,
            variant_options=product.variant_options
            if product.parent_product_id
            else None,
        )
        for product, parent_name in rows
    ]


@admin_router.get("", response_model=list[AdminPack], summary="Configurations")
async def admin_list_packs(
    request: Request, session: SessionDep, _admin: CurrentEditorialStaff
) -> list[AdminPack]:
    """Every configuration. Read-only, also open to the blog's editorial roles
    (the configurations an article cites)."""
    packs = (
        await session.exec(
            select(Pack).order_by(col(Pack.position), func.lower(col(Pack.name)))
        )
    ).all()
    base_url = public_base_url(request_origin(request))
    return [await _admin_view(session, pack, base_url) for pack in packs]


async def _check(
    session: SessionDep, body: PackWrite, pack_id: uuid.UUID | None
) -> str:
    slug = brand_service.slugify(body.slug or body.name)
    if not slug:
        raise AppError(
            code="pack.slug_invalid",
            status_code=422,
            message="Choose an address for this configuration.",
            details={"field": "slug"},
        )
    taken = (
        await session.exec(
            select(Pack.id).where(col(Pack.slug) == slug, col(Pack.id) != pack_id)
        )
    ).first()
    if taken is not None:
        raise AppError(
            code="pack.slug_taken",
            status_code=409,
            message="Another configuration already uses the address {slug}.",
            details={"slug": slug, "field": "slug"},
        )
    if body.media_id is not None:
        media = await session.get(MediaAsset, body.media_id)
        if media is None or not media.is_active:
            raise AppError(
                code="pack.media_not_found",
                status_code=422,
                message="Image not found.",
                details={"field": "media_id"},
            )
    if body.brand_id is not None and await session.get(Brand, body.brand_id) is None:
        raise AppError(
            code="brand.not_found", status_code=404, message="Brand not found."
        )
    seen: set[uuid.UUID] = set()
    for item in body.items:
        if item.product_id in seen:
            raise AppError(
                code="pack.item_duplicate",
                status_code=422,
                message="A product appears twice in the configuration.",
                details={"product_id": str(item.product_id), "field": "items"},
            )
        seen.add(item.product_id)
    if seen:
        rows = {
            p.id: p
            for p in (
                await session.exec(select(Product).where(col(Product.id).in_(seen)))
            ).all()
        }
        missing = seen - set(rows)
        if missing:
            raise AppError(
                code="pack.product_not_found",
                status_code=422,
                message="A product of the configuration no longer exists.",
                details={"product_id": str(next(iter(missing))), "field": "items"},
            )
        for item in body.items:
            product = rows[item.product_id]
            if product.gift_card_amount is not None:
                # The configuration's discount would shrink the card issued.
                raise AppError(
                    code="pack.item_gift_card",
                    status_code=422,
                    message="A gift card cannot be part of a configuration: {name}.",
                    details={
                        "name": product.name,
                        "product_id": str(product.id),
                        "field": "items",
                    },
                )
            if not item.is_optional and needs_variant(product):
                # The cart refuses a parent whose variant must be chosen: the
                # variant itself is the component to add (decision of
                # 01/12/2026).
                raise AppError(
                    code="pack.item_has_variants",
                    status_code=422,
                    message=(
                        "{name} has variants: it cannot be a required item, "
                        "add the variant to sell instead."
                    ),
                    details={
                        "name": product.name,
                        "product_id": str(product.id),
                        "field": "items",
                    },
                )
    if body.is_published and not any(not i.is_optional for i in body.items):
        raise AppError(
            code="pack.empty",
            status_code=422,
            message="A published configuration needs at least one required product.",
            details={"field": "items"},
        )
    return slug


def _clean(
    incoming: dict[str, dict[str, Any]],
    previous: dict[str, dict[str, Any]] | None,
    source: dict[str, Any],
    fields: tuple[str, ...],
) -> dict[str, dict[str, Any]]:
    try:
        return clean_translations(
            incoming, previous=previous, source_values=source, fields=fields
        )
    except InvalidTranslations as exc:
        raise AppError(
            code="pack.translations",
            status_code=400,
            message="Invalid translations.",
            details={"field": "translations", "problem": str(exc)},
        ) from exc


async def _save(
    session: SessionDep, pack: Pack, body: PackWrite, slug: str, base_url: str
) -> AdminPack:
    pack.name = body.name.strip()
    pack.slug = slug
    pack.summary = (body.summary or "").strip() or None
    pack.description = clean_html((body.description or "").strip()) or None
    pack.media_id = body.media_id
    pack.brand_id = body.brand_id
    pack.is_published = body.is_published
    pack.position = body.position
    pack.discount_pct = body.discount_pct
    pack.modify_at = utcnow()
    pack.translations = _clean(
        clean_html_translations(body.translations, ("description",)),
        # Cleaned too: cleaning a legacy text alone is not an edit, so it never
        # marks a stale translation as up to date.
        clean_html_translations(pack.translations, ("description",)),
        {"name": pack.name, "summary": pack.summary, "description": pack.description},
        PACK_FIELDS,
    )
    session.add(pack)
    await session.flush()
    previous = {i.product_id: i for i in await pack_items(session, pack.id)}
    for row in previous.values():
        await session.delete(row)
    await session.flush()
    for position, item in enumerate(body.items):
        note = (item.note or "").strip() or None
        before = previous.get(item.product_id)
        session.add(
            PackItem(
                pack_id=pack.id,
                product_id=item.product_id,
                quantity=item.quantity,
                position=position,
                is_optional=item.is_optional,
                note=note,
                translations=_clean(
                    item.translations,
                    before.translations if before else None,
                    {"note": note},
                    PACK_ITEM_FIELDS,
                ),
            )
        )
    pack_id = pack.id
    await session.commit()
    saved = await session.get(Pack, pack_id)
    assert saved is not None
    return await _admin_view(session, saved, base_url)


@admin_router.post("", response_model=AdminPack, status_code=201)
async def admin_create_pack(
    body: PackWrite, request: Request, session: SessionDep, _admin: CurrentSuperUser
) -> AdminPack:
    slug = await _check(session, body, None)
    return await _save(
        session,
        Pack(name=body.name, slug=slug),
        body,
        slug,
        public_base_url(request_origin(request)),
    )


@admin_router.put("/{pack_id}", response_model=AdminPack)
async def admin_update_pack(
    pack_id: uuid.UUID,
    body: PackWrite,
    request: Request,
    session: SessionDep,
    _admin: CurrentSuperUser,
) -> AdminPack:
    pack = await session.get(Pack, pack_id)
    if pack is None:
        raise _not_found()
    slug = await _check(session, body, pack_id)
    return await _save(
        session, pack, body, slug, public_base_url(request_origin(request))
    )


@admin_router.delete("/{pack_id}", status_code=204)
async def admin_delete_pack(
    pack_id: uuid.UUID, session: SessionDep, _admin: CurrentSuperUser
) -> None:
    pack = await session.get(Pack, pack_id)
    if pack is None:
        raise _not_found()
    await session.delete(pack)
    await session.commit()
