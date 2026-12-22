"""The product of a cart line, checked for sale and priced for the customer.

``get_active_product_or_404`` refuses what cannot be sold (gone, a parent
with variants, an article on quote, a price known to be wrong) and sets
``base_price`` to the customer's price on the line's import mode. The cart,
the checkout, the packs and the quote requests price their lines with it.
"""

import uuid
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.features.product.models.product import Product
from app.features.product.services.group_pricing import customer_price
from app.features.product.services.pricing import calculate_sale_price
from app.features.product.services.publication import (
    price_blockers,
    publication_blockers,
)
from app.features.product.services.sale_mode import is_quote_only
from app.features.shipping.services.import_routes import import_route_for_level
from app.utils.money import quantize_amount


async def get_active_product_or_404(
    session: AsyncSession,
    *,
    product_id: uuid.UUID,
    user: Any = None,
    service_level: str | None = None,
    allow_quote_only: bool = False,
) -> Product:
    """Get active product or 404, priced for ``user`` (``product.base_price``).

    A product sold on quote only (``sale_mode = quote``, or its parent's) is
    refused (``cart.item.quote_only``) unless ``allow_quote_only``: a quote
    request, the cart rebuilt from an accepted quote and its checkout, a
    wishlist or a delivery estimate take it.

    The price is the customer's: their group's price or discount on the
    reference price (product/services/group_pricing.py). It is set without
    marking the row dirty — for a fixed-price article ``base_price`` *is* the
    stored reference price, which a later flush must never overwrite.
    """
    product, _ = await resolve_product(
        session,
        product_id=product_id,
        user=user,
        service_level=service_level,
        allow_quote_only=allow_quote_only,
    )
    return product


async def resolve_product(
    session: AsyncSession,
    *,
    product_id: uuid.UUID,
    user: Any = None,
    service_level: str | None = None,
    allow_quote_only: bool = False,
) -> tuple[Product, bool]:
    """``get_active_product_or_404``, and whether the product is sold on
    quote only.

    A product on quote needs no computable price to be published (decision of
    01/12/2026): when its price cannot be computed (no weight, no customs
    rate…), ``base_price`` is left at 0 — the quote prices it.
    """
    product = await session.get(Product, product_id)
    if product is None or not product.is_active or not product.is_admin_active:
        raise AppError(
            code="cart.product.not_found",
            status_code=404,
            message="This item is no longer for sale.",
            details={"product_id": str(product_id)},
        )

    if getattr(product, "has_variants", False) and not getattr(
        product, "variants_optional", False
    ):
        # The parent is the storefront entry; only a chosen variant is sold —
        # unless its variants are options over the base product, which is
        # then sold as is.
        raise AppError(
            code="cart.product.has_variants",
            status_code=409,
            message="Choose a variant of this item.",
            details={"product_id": str(product_id)},
        )
    quote_only = await is_quote_only(session, product)
    if quote_only and not allow_quote_only:
        raise AppError(
            code="cart.item.quote_only",
            status_code=409,
            message="This item is sold on quote: request a quote.",
            details={"product_id": str(product_id)},
        )
    # A product whose customs rate or weight is missing prices below cost
    # (see services/publication.py). Refuse the sale rather than honour a
    # price we know to be wrong — this also covers carts filled before the
    # product lost its rate. A product on quote skips the price checks.
    blockers = await publication_blockers(session, product)
    if blockers:
        raise AppError(
            code="cart.product.not_purchasable",
            status_code=409,
            message="This item is not available for sale at the moment.",
            details={"product_id": str(product_id), "blockers": blockers},
        )

    if quote_only and await price_blockers(session, product):
        set_committed_value(product, "base_price", Decimal("0"))
        return product, quote_only
    await _price_for_customer(session, product, user, service_level=service_level)
    return product, quote_only


#: Errors of the catalogue pricing that leave a requested line to the
#: admin's price (a parent with variants, a product not priced yet): a quote
#: request is a question, not a sale. The admin screen marks such a line and
#: the quote cannot be issued with it (``quote.line_not_orderable``).
QUOTE_PRICE_LATER = frozenset(
    {"cart.product.has_variants", "cart.product.not_purchasable"}
)


async def quote_request_line(
    session: AsyncSession,
    *,
    product_id: uuid.UUID,
    quantity: int,
    user: Any,
    currency: str,
    service_level: str | None = None,
) -> dict[str, str | None]:
    """The snapshot line of a quote request, named and priced by the server
    for ``user`` (nothing priced comes from the browser). Raises
    ``cart.product.not_found`` for an article no longer for sale."""
    product = await session.get(Product, product_id)
    if product is None or not product.is_active or not product.is_admin_active:
        raise AppError(
            code="cart.product.not_found",
            status_code=404,
            message="This item is no longer for sale.",
            details={"product_id": str(product_id)},
        )
    unit_price = Decimal("0.00")
    try:
        priced = await get_active_product_or_404(
            session,
            product_id=product_id,
            user=user,
            service_level=service_level,
            allow_quote_only=True,
        )
        unit_price = quantize_amount(Decimal(str(priced.base_price or 0)), currency)
    except AppError as exc:
        if exc.code not in QUOTE_PRICE_LATER:
            raise
    line_total = quantize_amount(unit_price * quantity, currency)
    return {
        "product_id": str(product.id),
        "product_name": product.name,
        "image_url": getattr(product, "image_url", None)
        or getattr(product, "supplier_image_url", None),
        "quantity": str(quantity),
        "unit_price": str(unit_price),
        "line_total": str(line_total),
        "import_service_level": service_level,
    }


_REFERENCE_PRICES_KEY = "cart_reference_prices"


async def line_level(session: AsyncSession, service_level: str | None) -> str | None:
    """The import mode a line is really priced on: the one asked when it is
    on offer, else the default route's (None when there is no import route)."""
    route = await import_route_for_level(session, service_level)
    return route.service_level if route is not None else None


async def levels_of(
    session: AsyncSession, items: Iterable[Any]
) -> dict[uuid.UUID, str | None]:
    """``product_id → import mode`` of cart lines or of a request's entries."""
    return {
        item.product_id: await line_level(
            session, getattr(item, "import_service_level", None)
        )
        for item in items
    }


async def _price_for_customer(
    session: AsyncSession,
    product: Product,
    user: Any,
    *,
    service_level: str | None = None,
) -> Decimal:
    """Set ``product.base_price`` to what ``user`` pays, once per request.

    An import-mode product is priced freight included, on the route of the
    line's ``service_level`` — the default import route when the line has
    none. The cart used to price with no route at all, hence no freight,
    while the product page showed the freight-inclusive price: the import
    freight was billed nowhere.

    The reference price is computed on first sight and kept in the session:
    a second lookup of the same product never discounts the discounted price.
    """
    info = getattr(session, "info", None)
    cache: dict[tuple[uuid.UUID, str | None], Decimal] = (
        info.setdefault(_REFERENCE_PRICES_KEY, {}) if isinstance(info, dict) else {}
    )
    route = await import_route_for_level(session, service_level)
    key = (product.id, route.service_level if route is not None else None)
    reference = cache.get(key)
    if reference is None:
        reference = await calculate_sale_price(session, product, import_route=route)
        cache[key] = reference
    price = await customer_price(
        session, product=product, reference=reference, user=user
    )
    set_committed_value(product, "base_price", price)
    return price
