"""Publication eligibility for storefront products (audit items F1 / F5).

Two inputs of the CAF price are filled by nobody in the supplier sync and used
to default to a silent zero:

* **customs rate** (F1) — a product with no rate, and whose category carries no
  default either, priced as if customs were 0 %, i.e. 16-30+ points under cost.
* **weight** (F5) — a product with no weight gets a billable weight of 0, so the
  variable import freight vanishes from the CAF base.

Both produce a *plausible but wrong* price rather than an error, which is why
they are gated here instead of being left to the pricing service: a product
whose price cannot be computed truthfully must not be sellable at all.

The gate depends on the product's ``pricing_mode``:

* ``import`` — customs rate and weight are required (the two silent zeros);
* ``domestic`` — no customs, no import freight: neither is required;
* ``fixed`` — the admin typed the price: only a positive ``base_price`` is
  required (a fixed price of 0 would sell the product for nothing).

Dimensions are deliberately **not** required: without them the billable weight
falls back to the real weight, which under-bills bulky-but-light items but never
invents a number. That fallback is the documented behaviour (see the risk table
in the internal work plan); only the silent zeros are
blocking.

A product sold on quote only (``sale_mode = quote``, its own or its
parent's) needs no computable price to be published (owner decision of
01/12/2026): its price and delivery come from the quote. Only the draft and
content checks apply to it; when its price cannot be computed, the storefront
shows « Sur devis » whatever its price hint (``sale_mode.effective_rules``).

Use ``publication_conditions()`` to filter storefront queries, and
``publication_blockers()`` to explain a single product (cart guard, admin);
``price_blockers()`` gives the price-related reasons alone.
"""

from __future__ import annotations

from collections.abc import Collection
from decimal import Decimal
from typing import Any

from sqlalchemy import false, not_
from sqlalchemy import select as sa_select
from sqlmodel import and_, col, or_, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.place.models import Place
from app.features.product.models.product import PricingMode, Product
from app.features.product.services.category_tree import (
    inherited_customs_rate_subquery,
)
from app.features.shipping.services.origin import CUSTOMS_REGIME_DOMESTIC

CUSTOMS_RATE_UNRESOLVED = "customs_rate_unresolved"
WEIGHT_MISSING = "weight_missing"
FIXED_PRICE_MISSING = "fixed_price_missing"
#: The cost is in a currency with no rate in force: no price can be computed.
CURRENCY_RATE_MISSING = "currency_rate_missing"
#: Created as a draft by a sync / import: the admin has not published it yet.
DRAFT = "draft"
#: Switched off (archived, or hidden by the admin's toggle).
INACTIVE = "inactive"
#: A synced row with no content yet: waiting for Icecat, not published as is.
NOT_ENRICHED = "not_enriched"
#: A variant whose parent the storefront does not list: no page reaches it.
PARENT_HIDDEN = "parent_hidden"


def customs_rate_condition() -> Any:
    """SQL: the product's customs rate resolves, on itself or on its category.

    The category default — its own, else the nearest ancestor's — is read
    through a correlated subquery so callers do not have to add a join to
    their existing statement.
    """
    category_default_customs = inherited_customs_rate_subquery()
    # A domestic origin clears no border: the rate is not needed. Domestic =
    # explicit 'domestic' regime on the supplier place, or same country as
    # the main warehouse. (The customs-free countries setting is a runtime
    # list; a product from such a supplier still needs a rate — or the
    # place flagged 'domestic' — to pass this SQL gate.)
    main_warehouse_country = (
        select(col(Place.country))
        .where(col(Place.is_main_warehouse).is_(True))
        .limit(1)
        .scalar_subquery()
    )
    domestic_origin = (
        select(col(Place.id))
        .where(
            col(Place.id) == col(Product.supplier_place_id),
            or_(
                col(Place.customs_regime) == CUSTOMS_REGIME_DOMESTIC,
                and_(
                    col(Place.customs_regime).is_(None),
                    col(Place.country).is_not(None),
                    col(Place.country) == main_warehouse_country,
                ),
            ),
        )
        .exists()
    )
    return or_(
        col(Product.customs_rate_pct).is_not(None),
        category_default_customs.is_not(None),
        domestic_origin,
    )


def weight_condition() -> Any:
    """SQL: the product has a usable weight for the freight computation."""
    return and_(col(Product.weight).is_not(None), col(Product.weight) > 0)


def content_ready_condition() -> Any:
    """SQL: the product carries storefront content.

    A synced row is a bare supplier line until Icecat enriches it
    (``is_enriched``); a manual product's content was written by the admin —
    there is nothing to wait for, it is publishable as entered. The admin can
    also publish a synced row as it stands (``published_without_enrichment``:
    a file import, an item Icecat does not know).
    """
    return or_(
        col(Product.is_enriched).is_(True),
        col(Product.is_supplier_managed).is_(False),
        col(Product.published_without_enrichment).is_(True),
    )


def has_storefront_content(product: Any) -> bool:
    """Python twin of :func:`content_ready_condition` for a loaded product."""
    return (
        bool(getattr(product, "is_enriched", False))
        or not getattr(product, "is_supplier_managed", False)
        or bool(getattr(product, "published_without_enrichment", False))
    )


def price_ready_condition() -> Any:
    """SQL: the product's price can be computed truthfully (SQL twin of
    :func:`price_blockers`, the currency rate apart)."""
    return and_(
        or_(
            col(Product.pricing_mode) != PricingMode.IMPORT.value,
            and_(customs_rate_condition(), weight_condition()),
        ),
        or_(
            col(Product.pricing_mode) != PricingMode.FIXED.value,
            col(Product.base_price) > 0,
        ),
    )


def storefront_visible_condition() -> Any:
    """SQL: the storefront catalogue lists the product (its query's gates,
    the ``parent_product_id IS NULL`` of the listing apart)."""
    return and_(
        col(Product.is_active).is_(True),
        col(Product.is_admin_active).is_(True),
        content_ready_condition(),
        *publication_conditions(),
    )


def parent_listed_condition() -> Any:
    """SQL: the product has no parent, or the storefront lists its parent
    (a variant is only reached through its parent's page)."""
    listed_parents = (
        select(col(Product.id)).where(storefront_visible_condition()).correlate(None)
    )
    return or_(
        col(Product.parent_product_id).is_(None),
        col(Product.parent_product_id).in_(listed_parents),
    )


def currency_rate_missing_condition(known_currencies: Collection[str]) -> Any:
    """SQL: the cost is in a currency with no rate in ``known_currencies``
    (the reference currency and the rates in force), so the price of a
    non-fixed product cannot be computed. The catalogue still lists it; its
    page and the cart refuse it."""
    from app.features.product.services.sale_mode import quote_condition

    return and_(
        not_(quote_condition()),
        col(Product.is_service).is_not(True),
        col(Product.pricing_mode) != PricingMode.FIXED.value,
        col(Product.cost_amount).is_not(None),
        col(Product.cost_currency).is_not(None),
        col(Product.cost_currency) != "",
        col(Product.cost_currency).not_in(list(known_currencies)),
    )


def storefront_ready_condition(known_currencies: Collection[str]) -> Any:
    """SQL: a customer can find the product and buy it — the condition
    :func:`storefront_blockers` names the failures of (the admin's
    « Vitrine » column and its « Masqués » filter)."""
    return and_(
        storefront_visible_condition(),
        parent_listed_condition(),
        not_(currency_rate_missing_condition(known_currencies)),
    )


async def known_currencies(session: AsyncSession) -> set[str] | None:
    """The currencies a cost can be converted from (reference + rates in
    force), ``None`` when the referential cannot be read."""
    from app.features.product.services.pricing import PricingContext

    try:
        context = await PricingContext.for_session(session)
    except Exception:  # noqa: BLE001 - never blocks the listing on a referential
        return None
    return {context.reference_currency, *context.fx_rates}


def publication_conditions() -> list[Any]:
    """SQL conditions a product must satisfy to be shown on the storefront.

    Meant to be spread into an existing ``select(Product).where(...)``. A
    product sold on quote only needs no computable price.
    """
    from app.features.product.services.sale_mode import quote_condition

    return [
        col(Product.is_draft).is_(False),
        or_(quote_condition(), price_ready_condition()),
    ]


async def _currency_rate_missing(session: AsyncSession, product: Product) -> bool:
    from app.features.product.services.pricing import PricingContext

    raw_cost = getattr(product, "cost_amount", None)
    currency = getattr(product, "cost_currency", None)
    if raw_cost is None or not currency:
        return False
    try:
        context = await PricingContext.for_session(session)
    except Exception:  # noqa: BLE001 - never blocks on an unreadable referential
        return False
    return currency != context.reference_currency and currency not in context.fx_rates


async def price_blockers(session: AsyncSession, product: Product) -> list[str]:
    """The reasons the product's price cannot be computed truthfully; empty
    when it can. Whatever its sale mode."""
    # Imported here: pricing imports nothing from this module, but keeping the
    # dependency one-way and lazy avoids any import cycle as both grow.
    from app.features.product.services.pricing import (
        resolve_effective_customs_rate_pct,
        resolve_pricing_mode,
    )

    blockers: list[str] = []
    mode = resolve_pricing_mode(product)

    if mode is PricingMode.FIXED:
        base_price = getattr(product, "base_price", None)
        try:
            if base_price is None or Decimal(str(base_price)) <= 0:
                blockers.append(FIXED_PRICE_MISSING)
        except Exception:
            blockers.append(FIXED_PRICE_MISSING)
        return blockers

    # A cost in a currency whose rate is missing or expired has no price: the
    # product page and the cart answered 500 (functional audit, November
    # 2026). Not sellable until the rate is entered — the page says « not
    # found », the cart « not available », and the catalogue hides the price.
    if await _currency_rate_missing(session, product):
        blockers.append(CURRENCY_RATE_MISSING)

    if mode is PricingMode.DOMESTIC:
        return blockers

    if await resolve_effective_customs_rate_pct(session, product) is None:
        blockers.append(CUSTOMS_RATE_UNRESOLVED)

    weight = getattr(product, "weight", None)
    if weight is None or float(weight) <= 0:
        blockers.append(WEIGHT_MISSING)

    return blockers


async def publication_blockers(
    session: AsyncSession,
    product: Product,
) -> list[str]:
    """Return the reasons a product may not be published, empty when publishable.

    A product sold on quote only skips the price-related reasons: the quote
    sets its price and delivery (its content is checked by the caller, as for
    any product).
    """
    from app.features.product.services.sale_mode import (
        is_quote,
        is_quote_only,
        own_rule,
    )

    blockers: list[str] = []
    if getattr(product, "is_draft", False):
        blockers.append(DRAFT)
    # The product's own rule first: no query for the (usual) direct sale of
    # an article with no parent and no variants.
    related = getattr(product, "parent_product_id", None) is not None or getattr(
        product, "has_variants", False
    )
    on_quote = is_quote(own_rule(product)) or (
        bool(related) and await is_quote_only(session, product)
    )
    if on_quote:
        return blockers
    return blockers + await price_blockers(session, product)


async def storefront_blockers(
    session: AsyncSession, products: list[Product]
) -> dict[Any, list[str]]:
    """Why a customer cannot find or buy each product — empty when they can.

    The admin listing's « Vitrine » column: each gate of
    :func:`storefront_ready_condition` named. One query for the whole page,
    whatever its size, plus the rates referential.
    """
    from app.features.product.services.sale_mode import quote_condition

    ids = [p.id for p in products]
    if not ids:
        return {}
    currencies = await known_currencies(session)
    currency_missing = (
        currency_rate_missing_condition(currencies)
        if currencies is not None
        else false()
    )
    # sqlalchemy.select: sqlmodel's typed select stops at four columns, so it
    # runs on the session's connection (same transaction).
    connection = await session.connection()
    rows = (
        await connection.execute(
            sa_select(
                col(Product.id),
                quote_condition().label("on_quote"),
                price_ready_condition().label("price_ready"),
                customs_rate_condition().label("customs_ok"),
                weight_condition().label("weight_ok"),
                parent_listed_condition().label("parent_ok"),
                currency_missing.label("currency_missing"),
            ).where(col(Product.id).in_(ids))
        )
    ).all()
    flags = {row[0]: tuple(bool(v) for v in row[1:]) for row in rows}

    out: dict[Any, list[str]] = {}
    for product in products:
        blockers: list[str] = []
        if not product.is_active or not product.is_admin_active:
            blockers.append(INACTIVE)
        if not has_storefront_content(product):
            blockers.append(NOT_ENRICHED)
        if product.is_draft:
            blockers.append(DRAFT)
        on_quote, price_ready, customs_ok, weight_ok, parent_ok, no_rate = flags.get(
            product.id, (False, True, True, True, True, False)
        )
        if not on_quote and not price_ready:
            # The storefront query's own test (the stored pricing mode).
            if product.pricing_mode == PricingMode.FIXED.value:
                blockers.append(FIXED_PRICE_MISSING)
            else:
                if not customs_ok:
                    blockers.append(CUSTOMS_RATE_UNRESOLVED)
                if not weight_ok:
                    blockers.append(WEIGHT_MISSING)
        if no_rate:
            blockers.append(CURRENCY_RATE_MISSING)
        if not parent_ok:
            blockers.append(PARENT_HIDDEN)
        out[product.id] = blockers
    return out
