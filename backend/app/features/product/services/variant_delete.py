"""Deleting a variant for good, when nothing records that it was sold.

A variant created by mistake (a wrong option, a duplicate) used to stay
forever as a retired row. It may now be deleted, unless something keeps a
trace of it that a delete would break or falsify:

* **ordered**: an order line (and so possibly an invoice or a credit note);
* **quoted**: a quote request's lines;
* **supplier_order**: an order to a supplier;
* **received**: a reception tally of a grouped departure;
* **stock**: stock on hand somewhere, or any stock movement (a reception,
  an adjustment, a write-off: the audited stock history stays);
* **pack**: a component of a configuration;
* **review**: a customer review;
* **discount**: a discount or promotion targets it.

What only serves the variant goes with it: its carts and wishlists lines,
stock alerts, empty stock rows (never moved), price history, group
prices, characteristics, links, view counts, supplier mappings and
analytics.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Text, cast, delete, update
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.analytic.models.analytic_product import AnalyticsProduct
from app.features.analytic.models.analytic_sale import AnalyticsSale
from app.features.cart.models.cart import CartItem
from app.features.cart.models.quote_request import QuoteRequest
from app.features.departure.models import DepartureReceiptLine
from app.features.discount.models import Discount
from app.features.integrations.models.supplier_order import SupplierOrder
from app.features.integrations.models.supplier_sync import SupplierProductMapping
from app.features.inventory.models.inventory import Inventory
from app.features.inventory.models.stock_movement import InventoryStockMovement
from app.features.order.models.order_line import OrderLine
from app.features.product.models.pack import PackItem
from app.features.product.models.price_history import ProductPriceEntry
from app.features.product.models.product import Product
from app.features.product.models.stock_alert import StockAlert
from app.features.user.models.review import Review
from app.features.user.models.wishlist import WishlistItem


async def _exists(session: AsyncSession, statement: Any) -> bool:
    return bool((await session.exec(statement)).first())


async def deletion_blockers(session: AsyncSession, variant_id: uuid.UUID) -> list[str]:
    """Why the variant cannot be deleted (codes, see the module), empty when
    it can."""
    pattern = f"%{variant_id}%"
    checks: list[tuple[str, Any]] = [
        (
            "ordered",
            select(OrderLine.id)
            .where(col(OrderLine.product_id) == variant_id)
            .limit(1),
        ),
        (
            "quoted",
            select(QuoteRequest.id)
            .where(
                cast(col(QuoteRequest.items_snapshot), Text).like(pattern)
                | cast(col(QuoteRequest.quote_snapshot), Text).like(pattern)
            )
            .limit(1),
        ),
        (
            "supplier_order",
            select(SupplierOrder.id)
            .where(cast(col(SupplierOrder.lines_snapshot), Text).like(pattern))
            .limit(1),
        ),
        (
            "received",
            select(DepartureReceiptLine.id)
            .where(col(DepartureReceiptLine.product_id) == variant_id)
            .limit(1),
        ),
        (
            "stock",
            select(Inventory.id)
            .where(
                col(Inventory.product_id) == variant_id,
                col(Inventory.quantity) != 0,
            )
            .limit(1),
        ),
        (
            "stock",
            select(InventoryStockMovement.id)
            .where(col(InventoryStockMovement.product_id) == variant_id)
            .limit(1),
        ),
        (
            "pack",
            select(PackItem.id).where(col(PackItem.product_id) == variant_id).limit(1),
        ),
        (
            "review",
            select(Review.id).where(col(Review.product_id) == variant_id).limit(1),
        ),
        (
            "discount",
            select(Discount.id).where(col(Discount.product_id) == variant_id).limit(1),
        ),
    ]
    found: list[str] = []
    for code, statement in checks:
        if code not in found and await _exists(session, statement):
            found.append(code)
    return found


async def delete_variant_rows(session: AsyncSession, variant: Product) -> None:
    """Delete the variant and what only serves it (the tables whose key has
    no ``ON DELETE CASCADE``). Flushes, no commit; call
    :func:`deletion_blockers` first."""
    variant_id = variant.id
    inventory_ids = select(Inventory.id).where(col(Inventory.product_id) == variant_id)
    for statement in (
        delete(CartItem).where(col(CartItem.product_id) == variant_id),
        delete(WishlistItem).where(col(WishlistItem.product_id) == variant_id),
        delete(StockAlert).where(col(StockAlert.product_id) == variant_id),
        delete(Inventory).where(col(Inventory.id).in_(inventory_ids)),
        delete(ProductPriceEntry).where(
            col(ProductPriceEntry.product_id) == variant_id
        ),
        delete(SupplierProductMapping).where(
            col(SupplierProductMapping.local_product_id) == variant_id
        ),
        delete(AnalyticsProduct).where(col(AnalyticsProduct.product_id) == variant_id),
        update(AnalyticsSale)
        .where(col(AnalyticsSale.top_selling_product_id) == variant_id)
        .values(top_selling_product_id=None),
    ):
        await session.exec(statement)
    await session.delete(variant)
    await session.flush()


__all__ = ["delete_variant_rows", "deletion_blockers"]
