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
  one whose price is hidden hides the configuration's price too.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.inventory.services.availability import publish_with_availability
from app.features.product.crud.product import crud_product
from app.features.product.models.pack import Pack, PackItem
from app.features.product.models.product import BACKORDER_MODES, Product, ProductPublic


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
    mode = str(getattr(product.availability_mode, "value", product.availability_mode))
    if mode in BACKORDER_MODES:
        return True
    return Decimal(str(product.available_quantity or 0)) >= quantity


@dataclass
class PackLine:
    item: PackItem
    #: None: the catalogue does not show it (anymore).
    product: ProductPublic | None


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
                    *crud_product.storefront_conditions(),
                )
            )
        ).all()
    )
    await crud_product._apply_runtime_sale_prices(session, products)  # noqa: SLF001
    shown = {
        p.id: p
        for p in await publish_with_availability(session, products, customer=customer)
    }
    state = PackState(lines=[PackLine(i, shown.get(i.product_id)) for i in items])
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
            line.product is not None and orderable(line.product, line.item.quantity)
            for line in required
        )
    return state


__all__ = [
    "PackLine",
    "PackState",
    "orderable",
    "pack_items",
    "pack_state",
    "published_pack_name",
]
