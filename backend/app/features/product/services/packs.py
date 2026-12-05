"""Configurations as the storefront shows them (lot D1 of the brand and quote
chantier): the components the catalogue shows, at the customer's prices, the
« à partir de » price of the required ones, whether the whole can be ordered
and whether it goes through a quote.

Rules:

* the price is the sum of the required components' prices × quantities, on
  each one's default import mode (the cheapest the page shows first);
* a component hidden by the catalogue (unpublished, end of life) makes the
  configuration unavailable and unpriced: the page still shows the rest and
  the quote request;
* a required component sold on quote puts the whole configuration on quote;
  one whose price is hidden hides the configuration's price too;
* a parent whose variants must be chosen cannot go in a cart as it is (the
  cart refuses it): as a required component it makes the configuration
  unavailable, as an option it cannot be bought directly — the variant
  itself is the component to add;
* a variant is a component like any other (decision of 01/12/2026): it is
  shown when its parent is shown by the storefront and the variant itself is
  active and publishable (:func:`component_shown_condition`); it keeps its
  own name, price (supplement included) and stock, its parent's image when it
  has none, and the sale rule it inherits from its parent;
* the delay is the longest of the required components', counted as the
  product page counts it (``lead_times.delivery_days``): the days before the
  last leg, 0 when local stock covers every required component.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, or_
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import translated_values
from app.core.i18n import request_locale
from app.features.inventory.services.availability import publish_with_availability
from app.features.product.crud.product import crud_product
from app.features.product.models.pack import Pack, PackItem
from app.features.product.models.product import BACKORDER_MODES, Product, ProductPublic
from app.features.product.services.lead_times import delivery_days
from app.features.product.services.publication import (
    content_ready_condition,
    publication_conditions,
)


def component_shown_condition() -> Any:
    """SQL: a configuration shows this component — a product the storefront
    shows, or a variant whose parent the storefront shows and which is itself
    active, admin-active and publishable (the same publication rules: content,
    draft, a computable price unless sold on quote, its parent's quote mode
    included)."""
    # Not correlated with the outer ``products``: the parent is another row.
    shown_parents = (
        select(col(Product.id))
        .where(*crud_product.storefront_conditions())
        .correlate(None)
    )
    return or_(
        and_(*crud_product.storefront_conditions()),
        and_(
            col(Product.parent_product_id).is_not(None),
            col(Product.is_active).is_(True),
            col(Product.is_admin_active).is_(True),
            content_ready_condition(),
            *publication_conditions(),
            col(Product.parent_product_id).in_(shown_parents),
        ),
    )


def variant_label(options: dict[str, str] | None) -> str:
    """« 8 Go / Noir »: the option values that name a variant."""
    return " / ".join(
        str(value).strip() for value in (options or {}).values() if str(value).strip()
    )


async def published_pack_name(session: AsyncSession, pack_id: uuid.UUID) -> str | None:
    """The name of a published configuration (a quote request names it)."""
    pack = await session.get(Pack, pack_id)
    return pack.name if pack is not None and pack.is_published else None


async def pack_items(session: AsyncSession, pack_id: uuid.UUID) -> list[PackItem]:
    return list(
        (
            await session.exec(
                select(PackItem)
                .where(col(PackItem.pack_id) == pack_id)
                .order_by(col(PackItem.position))
            )
        ).all()
    )


def orderable(product: ProductPublic, quantity: int) -> bool:
    """The quantity can be ordered now (stock, or a mode that orders it)."""
    if product.is_service:
        return True  # nothing in stock to cover: always orderable
    mode = str(getattr(product.availability_mode, "value", product.availability_mode))
    if mode in BACKORDER_MODES:
        return True
    return Decimal(str(product.available_quantity or 0)) >= quantity


def needs_variant(product: Any) -> bool:
    """A parent whose variants must be chosen: the cart refuses it as it is."""
    return bool(getattr(product, "has_variants", False)) and not bool(
        getattr(product, "variants_optional", False)
    )


def buyable(product: ProductPublic | None) -> bool:
    """The component can go in a cart from the configuration page: shown,
    sold directly, priced, and not a parent whose variant must be chosen.
    Otherwise it goes through a quote."""
    return (
        product is not None
        and product.sale_mode != "quote"
        and Decimal(str(product.base_price or 0)) > 0
        and not needs_variant(product)
        and product.gift_card_amount is None
    )


@dataclass
class PackLine:
    item: PackItem
    #: None: the catalogue does not show it (anymore).
    product: ProductPublic | None
    #: A variant's parent (the product page that sells it), its name in the
    #: request's language.
    parent_id: uuid.UUID | None = None
    parent_name: str | None = None

    @property
    def buyable(self) -> bool:
        return buyable(self.product)


@dataclass
class PackState:
    lines: list[PackLine] = field(default_factory=list)
    #: Sum of the required components, None when one is missing or unpriced.
    price_from: Decimal | None = None
    #: Every required component is shown and can be ordered now.
    available: bool = False
    #: A required component is sold on quote only.
    on_quote: bool = False
    #: Every required component is shown by the catalogue.
    complete: bool = False
    #: Days to the customer: the longest of the required components (None
    #: when one is missing or the default route gives no delay).
    lead_days: int | None = None


async def pack_state(session: AsyncSession, pack: Pack, *, customer: Any) -> PackState:
    """The configuration for ``customer`` (a user, or None for a visitor)."""
    items = await pack_items(session, pack.id)
    if not items:
        return PackState()
    products = list(
        (
            await session.exec(
                select(Product).where(
                    col(Product.id).in_([i.product_id for i in items]),
                    component_shown_condition(),
                )
            )
        ).all()
    )
    await crud_product._apply_runtime_sale_prices(session, products)  # noqa: SLF001
    shown = {
        p.id: p
        for p in await publish_with_availability(session, products, customer=customer)
    }
    parents = await _parents(session, list(shown.values()))
    state = PackState()
    for item in items:
        public = shown.get(item.product_id)
        parent = (
            parents.get(public.parent_product_id)
            if public is not None and public.parent_product_id is not None
            else None
        )
        if public is not None and parent is not None:
            if not public.image_url and not public.supplier_image_url:
                # A variant without a picture of its own shows its parent's.
                public.image_url = parent.image_url
                public.supplier_image_url = parent.supplier_image_url
        state.lines.append(
            PackLine(
                item,
                public,
                parent_id=parent.id if parent is not None else None,
                parent_name=_name(parent) if parent is not None else None,
            )
        )
    required = [line for line in state.lines if not line.item.is_optional]
    state.complete = bool(required) and all(line.product for line in required)
    state.on_quote = any(
        line.product is not None and line.product.sale_mode == "quote"
        for line in required
    )
    if state.complete:
        prices = [
            Decimal(str(line.product.base_price)) * line.item.quantity
            for line in required
            if line.product is not None
        ]
        if all(price > 0 for price in prices):
            state.price_from = sum(prices, Decimal("0"))
        state.available = all(
            line.product is not None
            and not needs_variant(line.product)
            and orderable(line.product, line.item.quantity)
            for line in required
        )
        required_ids = {line.item.product_id for line in required}
        days = await delivery_days(
            session,
            [p for p in products if p.id in required_ids],
            {line.item.product_id: line.item.quantity for line in required},
        )
        if days:
            state.lead_days = max(days.values())
    return state


async def _parents(
    session: AsyncSession, publics: list[ProductPublic]
) -> dict[uuid.UUID, Product]:
    ids = {p.parent_product_id for p in publics if p.parent_product_id is not None}
    if not ids:
        return {}
    rows = await session.exec(select(Product).where(col(Product.id).in_(ids)))
    return {row.id: row for row in rows.all()}


def _name(product: Product) -> str:
    """The product's name in the request's language."""
    names = translated_values(product.translations, ("name",), request_locale())
    return str(names.get("name") or product.name)


__all__ = [
    "PackLine",
    "PackState",
    "buyable",
    "component_shown_condition",
    "needs_variant",
    "orderable",
    "pack_items",
    "pack_state",
    "published_pack_name",
    "variant_label",
]
