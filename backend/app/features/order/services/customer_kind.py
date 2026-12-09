"""Whether an order's customer is a consumer or a professional.

Frozen on the order at checkout (``Order.customer_kind``): the right of
withdrawal belongs to consumers only, and the customer's group or billing
details may change afterwards. A professional is a customer who bills to a
business registration number (``billing_tax_id``, the n° TAHITI) or who
belongs to a price group the shop validates (a professional group).
"""

from __future__ import annotations

import uuid

from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.order.models.order import CustomerKind
from app.features.product.models.price_group import PriceGroup
from app.features.user.models.user import User


async def customer_kind_for(
    session: AsyncSession, *, user_id: uuid.UUID, billing_tax_id: str | None
) -> CustomerKind:
    if billing_tax_id and billing_tax_id.strip():
        return CustomerKind.PROFESSIONAL
    user = await session.get(User, user_id)
    group_id = user.price_group_id if user is not None else None
    if group_id is not None:
        group = await session.get(PriceGroup, group_id)
        if group is not None and group.requires_validation:
            return CustomerKind.PROFESSIONAL
    return CustomerKind.CONSUMER


__all__ = ["customer_kind_for"]
