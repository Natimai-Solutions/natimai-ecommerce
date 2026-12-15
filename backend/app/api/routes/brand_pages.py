"""Brand sheets: the storefront brand page and the admin « Marques » screen
(chantier accueil et messagerie, lot BR; long text, banner and recommended
models: lot A of the brand and quote chantier).

Products are linked to a sheet from the supplier's manufacturer name
(``features/product/services/brands``). The storefront only shows validated
sheets; the admin checks the ones created on the fly, renames them, gives
them a logo and aliases, or merges a spelling into the right sheet.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_
from sqlmodel import col, select

from app.api.deps import CurrentSuperUser, CurrentUserOptional, SessionDep
from app.api.routes.media import request_origin
from app.core.content_i18n import (
    BRAND_FIELDS,
    BRAND_HIGHLIGHT_FIELDS,
    InvalidTranslations,
    translated_values,
    translation_status,
)
from app.core.datetimes import utcnow
from app.core.db import read_only
from app.core.errors import AppError
from app.core.i18n import offered_locales, request_locale
from app.features.base.page import Page
from app.features.content.homepage_collections import section_items
from app.features.content.homepage_sections import (
    audience_of,
    live_blocks,
    stored_config,
)
from app.features.content.models import HomepageBlock
from app.features.inventory.services.availability import publish_with_availability
from app.features.media.models import MediaAsset
from app.features.media.service import public_base_url, to_public
from app.features.product.crud.product import crud_product
from app.features.product.models.brand import Brand, BrandAlias, BrandHighlight
from app.features.product.models.product import Product, ProductPublic
from app.features.product.services import brands as brand_service
from app.features.product.services.brand_update import (
    BRAND_TEXT_FIELDS,
    clean_highlight_text,
    highlight_translations,
    set_brand_texts,
    set_brand_translations,
    website_url,
)

router = APIRouter(prefix="/brands", tags=["brand"])
admin_router = APIRouter(prefix="/admin/brands", tags=["admin-brand"])


class BrandLogo(BaseModel):
    src: str
    srcset: str | None = None
    width: int | None = None
    height: int | None = None


class BrandPagePublic(BaseModel):
    """What the storefront shows of a brand."""

    id: uuid.UUID
    name: str
    slug: str
    description: str | None = None
    logo: BrandLogo | None = None
    product_count: int = 0


class BrandHighlightPublic(BaseModel):
    """A recommended model of the brand page: the product, at the visitor's
    price, who it is for and why."""

    product: ProductPublic
    label: str | None = None
    pitch: str | None = None


class BrandPageFull(BrandPagePublic):
    """The brand page itself: the summary above plus the long text (HTML,
    cleaned by the storefront), the banner and « Notre sélection »."""

    long_description: str | None = None
    hero: BrandLogo | None = None
    highlights: list[BrandHighlightPublic] = []
    #: The quote block's own title and text, in the visitor's language;
    #: ``None``: the storefront's generic text.
    quote_title: str | None = None
    quote_text: str | None = None


class AdminBrandHighlight(BaseModel):
    """A line of « Notre sélection » in the admin, with the product's state
    (``visible``: the storefront shows it; otherwise the page skips it)."""

    #: The line itself (kept across saves: an AI draft of its hook refers
    #: to it).
    id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    supplier_sku: str | None = None
    visible: bool
    label: str | None = None
    pitch: str | None = None
    translations: dict[str, dict[str, Any]] = {}
    #: Per offered language: ``ok`` / ``stale`` / ``missing`` (lot 4).
    translation_status: dict[str, str] = {}
    #: An AI draft of the hook waits for review, per language.
    ai_pending: dict[str, bool] = {}
    #: The product's brand (sheet name, else the supplier's manufacturer).
    brand_name: str | None = None
    #: The product is of another brand than the page's.
    other_brand: bool = False


class BrandHighlightCandidate(BaseModel):
    """A product the admin may add to « Notre sélection »: on sale (active,
    not archived), the page's brand first, another brand tagged."""

    product_id: uuid.UUID
    product_name: str
    supplier_sku: str | None = None
    brand_name: str | None = None
    other_brand: bool = False


class BrandHighlightWrite(BaseModel):
    product_id: uuid.UUID
    label: str | None = Field(default=None, max_length=60)
    pitch: str | None = Field(default=None, max_length=240)
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)


class BrandHighlightsWrite(BaseModel):
    """The whole selection, in its order (one call: no half-applied order)."""

    items: list[BrandHighlightWrite] = Field(default_factory=list, max_length=24)


#: Whether a brand may appear on the homepage brand strip at all, whatever
#: the strip's own settings (``ok``: it is among the brands the shop lists,
#: ``listed_brands``), or the first reason it may not:
#: ``not_validated`` / ``hidden`` / ``no_slug``: the sheet itself;
#: ``no_storefront_product``: none of its products is shown by the
#: storefront (an empty brand page is never linked).
BrandStripEligibility = Literal[
    "ok",
    "not_validated",
    "hidden",
    "no_slug",
    "no_storefront_product",
]

#: Whether the homepage brand strip shows a brand, or the first reason it
#: does not (the admin translates the code): ``shown`` (on a strip every
#: visitor sees); ``shown_some_visitors`` (only on a strip restricted to an
#: audience: some languages, guests or customers, price groups); a
#: ``BrandStripEligibility`` reason; ``no_live_strip``: no brand strip is
#: published and live on the homepage; ``not_chosen``: the strips choose
#: their brands by hand, not this one; ``beyond_limit``: eligible, but the
#: strip is full (its limit).
BrandStripStatus = Literal[
    "shown",
    "shown_some_visitors",
    "not_validated",
    "hidden",
    "no_slug",
    "no_storefront_product",
    "no_live_strip",
    "not_chosen",
    "beyond_limit",
]


class AdminBrand(BrandPagePublic):
    """``product_count``: its active products (ready to sell or not);
    ``storefront_product_count``: those the storefront shows."""

    storefront_product_count: int
    #: Whether a strip may show it (the editor flags a chosen brand by it).
    strip_eligibility: BrandStripEligibility
    strip_status: BrandStripStatus
    is_validated: bool
    #: The description in the other offered languages.
    translations: dict[str, dict[str, Any]] = {}
    is_active: bool
    aliases: list[str] = []
    media_id: uuid.UUID | None = None
    long_description: str | None = None
    hero_media_id: uuid.UUID | None = None
    hero: BrandLogo | None = None
    highlight_count: int = 0
    quote_title: str | None = None
    quote_text: str | None = None
    website_url: str | None = None
    #: An AI draft waits for review (« généré, à relire »), per offered
    #: language: the sheet's own or the hook of one of its selected products.
    ai_pending: dict[str, bool] = {}
    #: Per offered language other than the shop's: ``ok`` (translated and up
    #: to date), ``stale`` (the French changed since) or ``missing`` (lot 4).
    translation_status: dict[str, str] = {}


class AdminBrandList(Page[AdminBrand]):
    to_validate: int


class BrandShowcaseStatus(BaseModel):
    """Why the automatic brand strip and the brand index show what they show
    (the admin explains an empty strip): brands with products on sale only."""

    #: Validated, shown brands: on the strip and the index.
    shown: int
    #: Of those, with a logo (the others are shown by their name).
    with_logo: int
    #: Brands still to validate: hidden from the shop until validated.
    to_validate: int
    #: Validated brands the admin hid.
    hidden: int


class BrandWrite(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    slug: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    long_description: str | None = Field(default=None, max_length=20000)
    media_id: uuid.UUID | None = None
    hero_media_id: uuid.UUID | None = None
    is_validated: bool = True
    is_active: bool = True
    aliases: list[str] = Field(default_factory=list, max_length=50)
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)
    quote_title: str | None = Field(default=None, max_length=120)
    quote_text: str | None = Field(default=None, max_length=300)
    #: The official website (the AI drafting reads it, nothing else).
    website_url: str | None = Field(default=None, max_length=300)


class BrandMerge(BaseModel):
    target_id: uuid.UUID


class LinkResult(BaseModel):
    linked: int


def _description(brand: Brand) -> str | None:
    """The description in the visitor's language (the source otherwise)."""
    texts = translated_values(brand.translations, BRAND_FIELDS, request_locale())
    return texts.get("description") or brand.description


def _long_description(brand: Brand) -> str | None:
    texts = translated_values(brand.translations, BRAND_FIELDS, request_locale())
    return texts.get("long_description") or brand.long_description


def _quote_texts(brand: Brand) -> tuple[str | None, str | None]:
    """The quote block's own title and text in the visitor's language. Each
    is optional: a missing one leaves the storefront's generic text."""
    texts = translated_values(brand.translations, BRAND_FIELDS, request_locale())
    return (
        texts.get("quote_title") or brand.quote_title,
        texts.get("quote_text") or brand.quote_text,
    )


async def _media_image(
    session: SessionDep, media_id: uuid.UUID | None, base_url: str
) -> BrandLogo | None:
    if media_id is None:
        return None
    media = await session.get(MediaAsset, media_id)
    if media is None or not media.is_active:
        return None
    described = to_public(media, base_url)
    return BrandLogo(
        src=described.url,
        srcset=described.srcset,
        width=described.width,
        height=described.height,
    )


async def highlights_of(
    session: SessionDep, brand_id: uuid.UUID
) -> list[BrandHighlight]:
    return list(
        (
            await session.exec(
                select(BrandHighlight)
                .where(col(BrandHighlight.brand_id) == brand_id)
                .order_by(col(BrandHighlight.position))
            )
        ).all()
    )


async def _public_highlights(
    session: SessionDep, brand_id: uuid.UUID, customer: Any
) -> list[BrandHighlightPublic]:
    """« Notre sélection », only what the catalogue shows: a model unpublished
    or at end of life leaves the selection without anyone touching it."""
    rows = await highlights_of(session, brand_id)
    if not rows:
        return []
    products = list(
        (
            await session.exec(
                select(Product).where(
                    col(Product.id).in_([r.product_id for r in rows]),
                    *crud_product.storefront_conditions(),
                )
            )
        ).all()
    )
    await crud_product._apply_runtime_sale_prices(session, products)  # noqa: SLF001
    published = {
        p.id: p
        for p in await publish_with_availability(session, products, customer=customer)
    }
    locale = request_locale()
    shown: list[BrandHighlightPublic] = []
    for row in rows:
        product = published.get(row.product_id)
        if product is None:
            continue
        texts = translated_values(row.translations, BRAND_HIGHLIGHT_FIELDS, locale)
        shown.append(
            BrandHighlightPublic(
                product=product,
                label=texts.get("label") or row.label,
                pitch=texts.get("pitch") or row.pitch,
            )
        )
    return shown


def _not_found() -> AppError:
    return AppError(code="brand.not_found", status_code=404, message="Brand not found.")


async def brand_logo(
    session: SessionDep, brand: Brand, base_url: str
) -> BrandLogo | None:
    logo = await _media_image(session, brand.media_id, base_url)
    if logo is not None:
        return logo
    if brand.image_url:
        return BrandLogo(src=brand.image_url)
    return None


async def _product_counts(
    session: SessionDep, brand_ids: list[uuid.UUID], *, storefront: bool = True
) -> dict[uuid.UUID, int]:
    """Products per brand. On the storefront (strip, sitemap, brand page),
    only what the catalogue shows: a brand whose products are hidden or not
    ready would lead to an empty page (review of PR 204)."""
    if not brand_ids:
        return {}
    conditions = (
        crud_product.storefront_conditions()
        if storefront
        else [
            col(Product.is_active).is_(True),
            # A variant counts with its product, as the catalogue lists it.
            col(Product.parent_product_id).is_(None),
        ]
    )
    rows = (
        await session.exec(
            select(col(Product.brand_id), func.count())
            .where(col(Product.brand_id).in_(brand_ids), *conditions)
            .group_by(col(Product.brand_id))
        )
    ).all()
    return {row[0]: int(row[1]) for row in rows if row[0] is not None}


# --------------------------------------------------------------- storefront


@router.get("/page/{slug}", response_model=BrandPageFull, summary="Brand page")
async def get_brand_page(
    slug: str,
    request: Request,
    response: Response,
    session: SessionDep,
    current_user: CurrentUserOptional,
) -> BrandPageFull:
    """A validated, active brand by its path (``/marque/<slug>``), with its
    recommended models at the prices of who asks (a visitor: the default
    group's)."""
    with read_only(session):
        brand = (
            await session.exec(select(Brand).where(col(Brand.slug) == slug.lower()))
        ).first()
        if brand is None or not brand.is_validated or not brand.is_active:
            raise _not_found()
        if current_user is not None:
            # The prices of the selection are this customer's.
            response.headers["Cache-Control"] = "no-store"
        base_url = public_base_url(request_origin(request))
        counts = await _product_counts(session, [brand.id])
        quote_title, quote_text = _quote_texts(brand)
        return BrandPageFull(
            id=brand.id,
            name=brand.name,
            slug=brand.slug or slug,
            description=_description(brand),
            logo=await brand_logo(session, brand, base_url),
            product_count=counts.get(brand.id, 0),
            long_description=_long_description(brand),
            hero=await _media_image(session, brand.hero_media_id, base_url),
            highlights=await _public_highlights(session, brand.id, current_user),
            quote_title=quote_title,
            quote_text=quote_text,
        )


async def listed_brands(session: SessionDep) -> list[tuple[Brand, int]]:
    """The brands the shop lists (index page, strip, sitemap): validated,
    shown, with an address and products on sale, the best-stocked first."""
    brands = (
        await session.exec(
            select(Brand).where(
                col(Brand.is_validated).is_(True),
                col(Brand.is_active).is_(True),
                col(Brand.slug).is_not(None),
            )
        )
    ).all()
    counts = await _product_counts(session, [b.id for b in brands])
    return [
        (brand, counts[brand.id])
        for brand in sorted(
            brands, key=lambda b: (-counts.get(b.id, 0), b.name.lower())
        )
        if counts.get(brand.id)
    ]


async def showcase(
    session: SessionDep,
    base_url: str,
    limit: int,
    *,
    listed: list[tuple[Brand, int]] | None = None,
) -> list[tuple[Brand, BrandLogo | None, int]]:
    """The homepage brand strip in automatic mode: the brands with a logo,
    best-stocked first, then those without one (shown by their name).
    ``listed``: ``listed_brands`` already read by the caller."""
    with_logo: list[tuple[Brand, BrandLogo | None, int]] = []
    by_name: list[tuple[Brand, BrandLogo | None, int]] = []
    if listed is None:
        listed = await listed_brands(session)
    for brand, count in listed:
        logo = await brand_logo(session, brand, base_url)
        (with_logo if logo is not None else by_name).append((brand, logo, count))
        if len(with_logo) >= limit:
            break
    return (with_logo + by_name)[:limit]


async def strip_brands(
    session: SessionDep,
    block: HomepageBlock,
    base_url: str,
    *,
    listed: list[tuple[Brand, int]] | None = None,
) -> list[tuple[Brand, BrandLogo | None]]:
    """The brands a homepage brand strip shows, in order, up to its limit.

    ``auto``: the showcase (``showcase``). ``manual``: the brands listed in
    the section, in their order, among those the shop lists
    (``listed_brands``: validated, shown, with an address and a product the
    storefront shows): a brand without any would link to an empty page.
    ``listed``: ``listed_brands`` already read by the caller.
    """
    config = stored_config(block.kind, block.config)
    if config is None:
        return []
    if listed is None:
        listed = await listed_brands(session)
    if config["mode"] != "manual":
        return [
            (brand, logo)
            for brand, logo, _count in await showcase(
                session, base_url, config["limit"], listed=listed
            )
        ]
    by_id = {brand.id: brand for brand, _count in listed}
    chosen: list[tuple[Brand, BrandLogo | None]] = []
    for item in await section_items(session, block.id):
        brand = by_id.get(item.brand_id) if item.brand_id else None
        if brand is None:
            continue
        chosen.append((brand, await brand_logo(session, brand, base_url)))
        if len(chosen) >= config["limit"]:
            break
    return chosen


def _for_everyone(block: HomepageBlock) -> bool:
    """The section's audience is every visitor (no language, scope or price
    group restriction)."""
    audience = audience_of(block.audience)
    return (
        audience.scope == "all"
        and not audience.locales
        and not audience.price_group_ids
    )


async def strip_statuses(
    session: SessionDep,
    brands: list[Brand],
    base_url: str,
) -> dict[uuid.UUID, tuple[BrandStripEligibility, BrandStripStatus]]:
    """Per brand, whether a homepage brand strip may show it
    (``BrandStripEligibility``) and whether one shows it now, or why not
    (``BrandStripStatus``), from the very functions the storefront renders
    it with (``listed_brands``, ``strip_brands``, ``live_blocks``)."""
    listed = await listed_brands(session)
    listed_ids = {brand.id for brand, _count in listed}
    strips = [
        block
        for block in await live_blocks(session, utcnow(), kind="brand_strip")
        if stored_config(block.kind, block.config) is not None
    ]
    shown: set[uuid.UUID] = set()
    shown_some: set[uuid.UUID] = set()
    chosen: set[uuid.UUID] = set()
    automatic = False
    for block in strips:
        on_strip = {
            brand.id
            for brand, _logo in await strip_brands(
                session, block, base_url, listed=listed
            )
        }
        (shown if _for_everyone(block) else shown_some).update(on_strip)
        config = stored_config(block.kind, block.config) or {}
        if config.get("mode") == "manual":
            chosen.update(
                item.brand_id
                for item in await section_items(session, block.id)
                if item.brand_id
            )
        else:
            automatic = True

    def eligibility(brand: Brand) -> BrandStripEligibility:
        if brand.id in listed_ids:
            return "ok"
        if not brand.is_validated:
            return "not_validated"
        if not brand.is_active:
            return "hidden"
        if not brand.slug:
            return "no_slug"
        return "no_storefront_product"

    def status(brand: Brand, eligible: BrandStripEligibility) -> BrandStripStatus:
        if brand.id in shown:
            return "shown"
        if brand.id in shown_some:
            return "shown_some_visitors"
        if eligible != "ok":
            return eligible
        if not strips:
            return "no_live_strip"
        if automatic or brand.id in chosen:
            return "beyond_limit"
        return "not_chosen"

    out: dict[uuid.UUID, tuple[BrandStripEligibility, BrandStripStatus]] = {}
    for brand in brands:
        eligible = eligibility(brand)
        out[brand.id] = (eligible, status(brand, eligible))
    return out


def _listed(brand: Brand, logo: BrandLogo | None, count: int) -> BrandPagePublic:
    return BrandPagePublic(
        id=brand.id,
        name=brand.name,
        slug=brand.slug or "",
        description=_description(brand),
        logo=logo,
        product_count=count,
    )


@router.get(
    "/showcase", response_model=list[BrandPagePublic], summary="Brands to showcase"
)
async def brand_showcase(
    request: Request,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=48)] = 24,
) -> list[BrandPagePublic]:
    """The validated brands with products on sale: those with a logo, the
    best-stocked first, then those without one."""
    return [
        _listed(brand, logo, count)
        for brand, logo, count in await showcase(
            session, public_base_url(request_origin(request)), limit
        )
    ]


@router.get("/directory", response_model=list[BrandPagePublic], summary="Brand index")
async def brand_directory(
    request: Request, session: SessionDep
) -> list[BrandPagePublic]:
    """Every brand the shop lists (``/marques``): validated, shown, with
    products on sale, by name."""
    base_url = public_base_url(request_origin(request))
    listed = sorted(await listed_brands(session), key=lambda r: r[0].name.lower())
    return [
        _listed(brand, await brand_logo(session, brand, base_url), count)
        for brand, count in listed
    ]


class BrandSitemapEntry(BaseModel):
    slug: str
    modify_at: str | None = None


@router.get("/sitemap", response_model=list[BrandSitemapEntry], summary="Brand pages")
async def brand_sitemap(session: SessionDep) -> list[BrandSitemapEntry]:
    """The brand pages search engines should know: validated, active, with
    products on sale (the storefront's sitemap.xml lists them, and the brand
    index when there is one)."""
    return [
        BrandSitemapEntry(
            slug=b.slug or "",
            modify_at=b.modify_at.isoformat() if b.modify_at else None,
        )
        for b in sorted(
            (brand for brand, _count in await listed_brands(session)),
            key=lambda b: b.slug or "",
        )
    ]


# -------------------------------------------------------------------- admin


async def _ai_pending(
    session: SessionDep, entity_type: str, ids: list[uuid.UUID]
) -> dict[uuid.UUID, set[str]]:
    """The languages in which an AI draft of these entities waits."""
    from app.features.ai_writing.models import AiDraft, DraftStatus

    if not ids:
        return {}
    rows = (
        await session.exec(
            select(col(AiDraft.entity_id), col(AiDraft.lang))
            .where(
                col(AiDraft.entity_type) == entity_type,
                col(AiDraft.entity_id).in_(ids),
                col(AiDraft.status) == DraftStatus.PROPOSED.value,
            )
            .distinct()
        )
    ).all()
    out: dict[uuid.UUID, set[str]] = {}
    for entity_id, lang in rows:
        out.setdefault(entity_id, set()).add(lang)
    return out


def _pending_flags(langs: set[str]) -> dict[str, bool]:
    return {lang: lang in langs for lang in offered_locales()}


async def _admin_view(
    session: SessionDep, brands: list[Brand], base_url: str
) -> list[AdminBrand]:
    ids = [b.id for b in brands]
    counts = await _product_counts(session, ids, storefront=False)
    # The storefront's own count and strip, to explain what the shop shows.
    shown_counts = await _product_counts(session, ids)
    strip = await strip_statuses(session, brands, base_url)
    aliases: dict[uuid.UUID, list[str]] = {}
    if ids:
        for row in (
            await session.exec(
                select(BrandAlias)
                .where(col(BrandAlias.brand_id).in_(ids))
                .order_by(col(BrandAlias.alias))
            )
        ).all():
            aliases.setdefault(row.brand_id, []).append(row.alias)
    highlight_counts: dict[uuid.UUID, int] = {}
    if ids:
        for brand_id, count in (
            await session.exec(
                select(col(BrandHighlight.brand_id), func.count())
                .where(col(BrandHighlight.brand_id).in_(ids))
                .group_by(col(BrandHighlight.brand_id))
            )
        ).all():
            highlight_counts[brand_id] = int(count)
    pending = await _ai_pending(session, "brand", ids)
    if ids:
        lines = (
            await session.exec(
                select(col(BrandHighlight.id), col(BrandHighlight.brand_id)).where(
                    col(BrandHighlight.brand_id).in_(ids)
                )
            )
        ).all()
        brand_of_line: dict[uuid.UUID, uuid.UUID] = dict(lines)
        for line_id, langs in (
            await _ai_pending(session, "brand_highlight", list(brand_of_line))
        ).items():
            pending.setdefault(brand_of_line[line_id], set()).update(langs)
    return [
        AdminBrand(
            id=b.id,
            name=b.name,
            slug=b.slug or "",
            description=b.description,
            logo=await brand_logo(session, b, base_url),
            product_count=counts.get(b.id, 0),
            storefront_product_count=shown_counts.get(b.id, 0),
            strip_eligibility=strip[b.id][0],
            strip_status=strip[b.id][1],
            is_validated=b.is_validated,
            is_active=b.is_active,
            aliases=aliases.get(b.id, []),
            media_id=b.media_id,
            translations=b.translations or {},
            long_description=b.long_description,
            hero_media_id=b.hero_media_id,
            hero=await _media_image(session, b.hero_media_id, base_url),
            highlight_count=highlight_counts.get(b.id, 0),
            quote_title=b.quote_title,
            quote_text=b.quote_text,
            website_url=b.website_url,
            ai_pending=_pending_flags(pending.get(b.id, set())),
            translation_status=translation_status(
                b.translations,
                {field: getattr(b, field) for field in BRAND_FIELDS},
                BRAND_FIELDS,
            ),
        )
        for b in brands
    ]


@admin_router.get(
    "/showcase-status",
    response_model=BrandShowcaseStatus,
    summary="What the brand strip and the brand index can show",
)
async def admin_showcase_status(
    session: SessionDep, _admin: CurrentSuperUser
) -> BrandShowcaseStatus:
    """Counts of the brands with products on sale, by why they are shown or
    not: the homepage admin explains an empty automatic brand strip."""
    brands = list((await session.exec(select(Brand))).all())
    counts = await _product_counts(session, [b.id for b in brands])
    selling = [b for b in brands if counts.get(b.id)]
    shown = [b for b in selling if b.is_validated and b.is_active and b.slug]
    return BrandShowcaseStatus(
        shown=len(shown),
        # The test of the strip itself (an inactive image is no logo).
        with_logo=sum([await brand_logo(session, b, "") is not None for b in shown]),
        to_validate=sum(1 for b in selling if not b.is_validated),
        hidden=sum(1 for b in selling if b.is_validated and not b.is_active),
    )


@admin_router.get("", response_model=AdminBrandList, summary="Brand sheets")
async def admin_list_brands(
    request: Request,
    session: SessionDep,
    _admin: CurrentSuperUser,
    q: Annotated[str | None, Query(max_length=100)] = None,
    to_validate: Annotated[bool, Query()] = False,
) -> AdminBrandList:
    """Every sheet, those to validate first, then by name."""
    query = select(Brand)
    if to_validate:
        query = query.where(col(Brand.is_validated).is_(False))
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        query = query.where(
            or_(
                col(Brand.name).ilike(pattern),
                col(Brand.id).in_(
                    select(col(BrandAlias.brand_id)).where(
                        col(BrandAlias.alias).ilike(pattern)
                    )
                ),
            )
        )
    brands = list(
        (
            await session.exec(
                query.order_by(col(Brand.is_validated), func.lower(col(Brand.name)))
            )
        ).all()
    )
    pending = (
        await session.exec(
            select(func.count())
            .select_from(Brand)
            .where(col(Brand.is_validated).is_(False))
        )
    ).one()
    return AdminBrandList(
        data=await _admin_view(
            session, brands, public_base_url(request_origin(request))
        ),
        count=len(brands),
        to_validate=int(pending),
    )


async def _check(
    session: SessionDep, body: BrandWrite, brand_id: uuid.UUID | None
) -> str:
    slug = brand_service.slugify(body.slug or body.name)
    taken = (
        await session.exec(
            select(Brand.id).where(col(Brand.slug) == slug, col(Brand.id) != brand_id)
        )
    ).first()
    if taken is not None:
        raise AppError(
            code="brand.slug_taken",
            status_code=409,
            message="Another brand already uses the address {slug}.",
            details={"slug": slug, "field": "slug"},
        )
    website_url(body.website_url)  # 422 brand.website_invalid
    for field, media_id in (
        ("media_id", body.media_id),
        ("hero_media_id", body.hero_media_id),
    ):
        if media_id is None:
            continue
        media = await session.get(MediaAsset, media_id)
        if media is None or not media.is_active:
            raise AppError(
                code="brand.media_not_found",
                status_code=422,
                message="Image not found.",
                details={"field": field},
            )
    return slug


async def _save(
    session: SessionDep, brand: Brand, body: BrandWrite, slug: str, base_url: str
) -> AdminBrand:
    old_name = brand.name
    brand.name = body.name.strip()
    brand.slug = slug
    # The same field rules as an accepted AI draft (one field at a time).
    set_brand_texts(brand, {field: getattr(body, field) for field in BRAND_TEXT_FIELDS})
    try:
        set_brand_translations(brand, body.translations)
    except InvalidTranslations as exc:
        raise AppError(
            code="brand.translations",
            status_code=400,
            message="Invalid translations.",
            details={"field": "translations", "problem": str(exc)},
        ) from exc
    brand.website_url = website_url(body.website_url)
    brand.media_id = body.media_id
    brand.hero_media_id = body.hero_media_id
    brand.is_validated = body.is_validated
    brand.is_active = body.is_active
    session.add(brand)
    await session.flush()
    await brand_service.set_aliases(session, brand, body.aliases)
    # Renamed: the former name stays an alias (the products the suppliers
    # still name so would go back to a new sheet « to validate »).
    await brand_service.keep_old_name(session, brand, old_name)
    brand_id = brand.id
    await session.commit()
    saved = await session.get(Brand, brand_id)
    assert saved is not None
    return (await _admin_view(session, [saved], base_url))[0]


@admin_router.post("", response_model=AdminBrand, status_code=201)
async def admin_create_brand(
    body: BrandWrite, request: Request, session: SessionDep, _admin: CurrentSuperUser
) -> AdminBrand:
    slug = await _check(session, body, None)
    if await brand_service.find_brand(session, body.name) is not None:
        raise AppError(
            code="brand.exists",
            status_code=409,
            message="A brand with this name already exists.",
            details={"field": "name"},
        )
    return await _save(
        session,
        Brand(name=body.name),
        body,
        slug,
        public_base_url(request_origin(request)),
    )


@admin_router.put("/{brand_id}", response_model=AdminBrand)
async def admin_update_brand(
    brand_id: uuid.UUID,
    body: BrandWrite,
    request: Request,
    session: SessionDep,
    _admin: CurrentSuperUser,
) -> AdminBrand:
    brand = await session.get(Brand, brand_id)
    if brand is None:
        raise _not_found()
    # Only a rename is checked: a sheet saved under its own name (or one of
    # its aliases) must stay editable, even beside a hidden namesake.
    renamed = brand_service.brand_key(body.name) != brand_service.brand_key(brand.name)
    same = await brand_service.find_brand(session, body.name) if renamed else None
    if same is not None and same.id != brand_id:
        raise AppError(
            code="brand.exists",
            status_code=409,
            message="A brand with this name already exists.",
            details={"field": "name"},
        )
    slug = await _check(session, body, brand_id)
    return await _save(
        session, brand, body, slug, public_base_url(request_origin(request))
    )


@admin_router.post("/{brand_id}/merge", response_model=AdminBrand)
async def admin_merge_brand(
    brand_id: uuid.UUID,
    body: BrandMerge,
    request: Request,
    session: SessionDep,
    _admin: CurrentSuperUser,
) -> AdminBrand:
    """This sheet is a spelling of another: its products and aliases move to
    the target, its name becomes an alias of it, and it goes."""
    source = await session.get(Brand, brand_id)
    target = await session.get(Brand, body.target_id)
    if source is None or target is None:
        raise _not_found()
    if source.id == target.id:
        raise AppError(
            code="brand.merge_self",
            status_code=400,
            message="A brand cannot be merged into itself.",
        )
    target_id = target.id
    await brand_service.merge_brands(session, source, target)
    await session.commit()
    merged = await session.get(Brand, target_id)
    assert merged is not None
    return (
        await _admin_view(session, [merged], public_base_url(request_origin(request)))
    )[0]


@admin_router.delete("/{brand_id}", status_code=204)
async def admin_delete_brand(
    brand_id: uuid.UUID, session: SessionDep, _admin: CurrentSuperUser
) -> None:
    """Delete a sheet: its products lose the link until the next pass links
    them again (to a new sheet to validate, or to an alias)."""
    brand = await session.get(Brand, brand_id)
    if brand is None:
        raise _not_found()
    selections = await brand_service.homepage_selections_of(session, brand_id)
    if selections:
        # The homepage selection would empty itself without a word: merge
        # the sheet into another one, or change the selection first.
        raise AppError(
            code="brand.in_use",
            status_code=409,
            message="This brand is used by a homepage selection: {titles}.",
            details={"titles": ", ".join(b.title or "—" for b in selections)},
        )
    await session.delete(brand)
    await session.commit()


@admin_router.post("/link", response_model=LinkResult)
async def admin_link_products(
    session: SessionDep, _admin: CurrentSuperUser
) -> LinkResult:
    """Link now the products without a sheet (the worker does it hourly)."""
    return LinkResult(linked=await brand_service.link_unbranded_products(session))


def _on_sale_conditions() -> list[Any]:
    """What may enter « Notre sélection »: what the storefront shows (active,
    not archived, with content, publishable), never a variant (reached
    through its parent) — the same test as the public page, so a product
    offered and accepted here is one the page shows."""
    return crud_product.storefront_conditions()


async def _brand_keys(session: SessionDep, brand_id: uuid.UUID) -> set[str]:
    """The normalized names of a brand: its own and its aliases'."""
    keys = {
        row
        for row in (
            await session.exec(
                select(BrandAlias.key).where(col(BrandAlias.brand_id) == brand_id)
            )
        ).all()
        if row
    }
    brand = await session.get(Brand, brand_id)
    if brand is not None and brand_service.brand_key(brand.name):
        keys.add(brand_service.brand_key(brand.name))
    return keys


async def _brand_names(
    session: SessionDep, products: list[Product]
) -> dict[uuid.UUID, str]:
    ids = {p.brand_id for p in products if p.brand_id is not None}
    if not ids:
        return {}
    rows = (
        await session.exec(select(Brand.id, Brand.name).where(col(Brand.id).in_(ids)))
    ).all()
    return {row[0]: row[1] for row in rows}


def _brand_of(
    product: Product,
    names: dict[uuid.UUID, str],
    brand_id: uuid.UUID,
    keys: set[str],
) -> tuple[str | None, bool]:
    """The product's brand name, and whether it is another brand's. A
    product not linked to a sheet yet is the page's own when its
    manufacturer is one of the brand's names (``keys``)."""
    name = (names.get(product.brand_id) if product.brand_id else None) or (
        product.manufacturer
    )
    if product.brand_id is None:
        return name, brand_service.brand_key(product.manufacturer) not in keys
    return name, product.brand_id != brand_id


async def _admin_highlights(
    session: SessionDep, brand_id: uuid.UUID
) -> list[AdminBrandHighlight]:
    rows = await highlights_of(session, brand_id)
    if not rows:
        return []
    ids = [r.product_id for r in rows]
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
                    col(Product.id).in_(ids), *crud_product.storefront_conditions()
                )
            )
        ).all()
    )
    names = await _brand_names(session, list(products.values()))
    keys = await _brand_keys(session, brand_id)
    pending = await _ai_pending(session, "brand_highlight", [r.id for r in rows])
    out: list[AdminBrandHighlight] = []
    for row in rows:
        product = products.get(row.product_id)
        if product is None:
            continue
        brand_name, other_brand = _brand_of(product, names, brand_id, keys)
        out.append(
            AdminBrandHighlight(
                id=row.id,
                product_id=row.product_id,
                product_name=product.name,
                supplier_sku=product.supplier_sku,
                visible=row.product_id in visible,
                label=row.label,
                pitch=row.pitch,
                translations=row.translations or {},
                translation_status=translation_status(
                    row.translations,
                    {"label": row.label, "pitch": row.pitch},
                    BRAND_HIGHLIGHT_FIELDS,
                ),
                ai_pending=_pending_flags(pending.get(row.id, set())),
                brand_name=brand_name,
                other_brand=other_brand,
            )
        )
    return out


@admin_router.get(
    "/{brand_id}/highlight-candidates",
    response_model=list[BrandHighlightCandidate],
    summary="Products that can be added to a brand page's selection",
)
async def admin_highlight_candidates(
    brand_id: uuid.UUID,
    session: SessionDep,
    _admin: CurrentSuperUser,
    search: Annotated[str, Query(min_length=2, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[BrandHighlightCandidate]:
    """Products on sale matching ``search`` (name, SKU, part number): the
    page's brand first, then the others, each tagged with its brand."""
    if await session.get(Brand, brand_id) is None:
        raise _not_found()
    pattern = f"%{search.strip()}%"
    keys = await _brand_keys(session, brand_id)
    # The page's brand first: linked to it, or not linked yet and made by it.
    own_first = case(
        (col(Product.brand_id) == brand_id, 0),
        (
            and_(
                col(Product.brand_id).is_(None),
                func.lower(func.trim(col(Product.manufacturer))).in_(sorted(keys)),
            ),
            0,
        ),
        else_=1,
    )
    products = list(
        (
            await session.exec(
                select(Product)
                .where(
                    *_on_sale_conditions(),
                    or_(
                        col(Product.name).ilike(pattern),
                        col(Product.supplier_sku).ilike(pattern),
                        col(Product.vendor_part_number).ilike(pattern),
                    ),
                )
                .order_by(own_first, col(Product.name), col(Product.id))
                .limit(limit)
            )
        ).all()
    )
    names = await _brand_names(session, products)
    out: list[BrandHighlightCandidate] = []
    for product in products:
        brand_name, other_brand = _brand_of(product, names, brand_id, keys)
        out.append(
            BrandHighlightCandidate(
                product_id=product.id,
                product_name=product.name,
                supplier_sku=product.supplier_sku,
                brand_name=brand_name,
                other_brand=other_brand,
            )
        )
    return out


@admin_router.get(
    "/{brand_id}/highlights",
    response_model=list[AdminBrandHighlight],
    summary="Recommended models of a brand page",
)
async def admin_get_highlights(
    brand_id: uuid.UUID, session: SessionDep, _admin: CurrentSuperUser
) -> list[AdminBrandHighlight]:
    if await session.get(Brand, brand_id) is None:
        raise _not_found()
    return await _admin_highlights(session, brand_id)


@admin_router.put(
    "/{brand_id}/highlights",
    response_model=list[AdminBrandHighlight],
    summary="Replace the recommended models of a brand page",
)
async def admin_replace_highlights(
    brand_id: uuid.UUID,
    body: BrandHighlightsWrite,
    session: SessionDep,
    _admin: CurrentSuperUser,
) -> list[AdminBrandHighlight]:
    """The whole selection in its order. A product appears once; it need not
    be of this brand (an accessory of another make can be recommended), but
    it must exist, and a product added now must be on sale (active, not
    archived). One already in the selection that has since left the
    catalogue stays: the page skips it and the admin flags it."""
    if await session.get(Brand, brand_id) is None:
        raise _not_found()
    seen: set[uuid.UUID] = set()
    for item in body.items:
        if item.product_id in seen:
            raise AppError(
                code="brand.highlight_duplicate",
                status_code=422,
                message="A product appears twice in the selection.",
                details={"product_id": str(item.product_id), "field": "items"},
            )
        seen.add(item.product_id)
    if seen:
        found = set(
            (
                await session.exec(select(Product.id).where(col(Product.id).in_(seen)))
            ).all()
        )
        missing = seen - found
        if missing:
            raise AppError(
                code="brand.highlight_product_not_found",
                status_code=422,
                message="A product of the selection no longer exists.",
                details={"product_id": str(next(iter(missing))), "field": "items"},
            )
    previous = {r.product_id: r for r in await highlights_of(session, brand_id)}
    added = seen - set(previous)
    if added:
        on_sale = set(
            (
                await session.exec(
                    select(Product.id).where(
                        col(Product.id).in_(added), *_on_sale_conditions()
                    )
                )
            ).all()
        )
        refused = [i.product_id for i in body.items if i.product_id in added - on_sale]
        if refused:
            raise AppError(
                code="brand.highlight_product_unavailable",
                status_code=422,
                message="A product added to the selection is not on sale.",
                details={"product_id": str(refused[0]), "field": "items"},
            )
    # Updated in place, not replaced: a line keeps its id (an AI draft of
    # its hook refers to it); only the lines left out go.
    for product_id, row in previous.items():
        if product_id not in seen:
            await session.delete(row)
    await session.flush()
    for position, item in enumerate(body.items):
        label = clean_highlight_text(item.label)
        pitch = clean_highlight_text(item.pitch)
        before = previous.get(item.product_id)
        try:
            translations = highlight_translations(
                item.translations,
                previous=before.translations if before else None,
                label=label,
                pitch=pitch,
            )
        except InvalidTranslations as exc:
            raise AppError(
                code="brand.translations",
                status_code=400,
                message="Invalid translations.",
                details={"field": "translations", "problem": str(exc)},
            ) from exc
        row = before or BrandHighlight(brand_id=brand_id, product_id=item.product_id)
        row.position = position
        row.label = label
        row.pitch = pitch
        row.translations = translations
        session.add(row)
    await session.commit()
    return await _admin_highlights(session, brand_id)
