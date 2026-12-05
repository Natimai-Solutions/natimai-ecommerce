"""Re-arming the restock alert (``restock.py``) once the local stock is back
above its threshold.

A leaf module: ``stock_release`` calls it when a reservation is put back,
and importing ``restock`` from there would close an import cycle
(``restock`` -> ``order.services.status`` -> ``stock_release``).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, update
from sqlmodel import col
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.features.inventory.services.availability import local_quantity_expression
from app.features.product.models.product import Product


async def default_threshold(session: AsyncSession | None = None) -> int:
    return max(int(await runtime_settings.get("restock_default_threshold", session)), 0)


def threshold_expression(default: int) -> Any:
    return func.coalesce(col(Product.restock_threshold), default)


async def rearm_if_restocked(
    session: AsyncSession, product: Product, local_quantity: Decimal
) -> None:
    """The local stock went back above the threshold: the next crossing is
    e-mailed again. Does not commit."""
    if product.restock_alerted_at is None:
        return
    threshold = (
        product.restock_threshold
        if product.restock_threshold is not None
        else await default_threshold(session)
    )
    if threshold <= 0 or local_quantity > threshold:
        product.restock_alerted_at = None
        session.add(product)


async def rearm_restocked(session: AsyncSession, product_ids: list[uuid.UUID]) -> int:
    """:func:`rearm_if_restocked` for the products whose local stock was just
    put back (an order's reservation released). Flushes, does not commit;
    returns how many were re-armed."""
    if not product_ids:
        return 0
    await session.flush()
    default = await default_threshold(session)
    local = local_quantity_expression()
    rearm = (
        update(Product)
        .where(
            col(Product.id).in_(set(product_ids)),
            col(Product.restock_alerted_at).is_not(None),
            or_(
                threshold_expression(default) <= 0,
                local > threshold_expression(default),
            ),
        )
        .values(restock_alerted_at=None)
        .execution_options(synchronize_session="fetch")
    )
    return int((await session.exec(rearm)).rowcount or 0)
