"""Returns, foundations (12/2026), on a real database: the delivery date
that starts the withdrawal period, and the customer kind frozen at checkout."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.order.models.order import CustomerKind, Order
from app.features.order.models.order_status import OrderStatus
from app.features.order.services.customer_kind import customer_kind_for
from app.features.order.services.status import set_order_status
from app.features.product.models.price_group import PriceGroup
from app.features.user.models.user import User


async def _buyer(session: AsyncSession, group: PriceGroup | None = None) -> User:
    buyer = User(
        email=f"buyer+{uuid.uuid4().hex[:8]}@test.local",
        is_active=True,
        hashed_password="x",
        price_group_id=group.id if group else None,
    )
    session.add(buyer)
    await session.flush()
    return buyer


@pytest.mark.asyncio
async def test_the_delivery_date_follows_the_delivered_status(
    db_session: AsyncSession,
) -> None:
    buyer = await _buyer(db_session)
    in_transit = OrderStatus(name="InTransit")
    db_session.add(in_transit)
    await db_session.flush()
    order = Order(
        user_id=buyer.id,
        order_status_id=in_transit.id,
        order_number=f"CMD-2026-{uuid.uuid4().int % 100000:05d}",
        total_amount=Decimal("100"),
    )
    db_session.add(order)
    await db_session.flush()
    assert order.delivered_at is None

    await set_order_status(
        db_session, order=order, status_name="Delivered", changed_by_id=None
    )
    first = order.delivered_at
    assert first is not None

    # Marked delivered by mistake, then back on its way: no delivery date.
    await set_order_status(
        db_session, order=order, status_name="InTransit", changed_by_id=None
    )
    assert order.delivered_at is None
    await set_order_status(
        db_session, order=order, status_name="Delivered", changed_by_id=None
    )
    assert order.delivered_at is not None and order.delivered_at >= first

    # Refunded afterwards: the order stays delivered on that date.
    delivered_on = order.delivered_at
    await set_order_status(
        db_session, order=order, status_name="Refunded", changed_by_id=None
    )
    assert order.delivered_at == delivered_on
    await db_session.commit()


@pytest.mark.asyncio
async def test_the_customer_kind(db_session: AsyncSession) -> None:
    pro_group = PriceGroup(
        code=f"PRO{uuid.uuid4().hex[:4]}",
        label="Professionnels",
        requires_validation=True,
        margin_rate_pct=Decimal("0"),
    )
    open_group = PriceGroup(
        code=f"FAM{uuid.uuid4().hex[:4]}",
        label="Famille",
        requires_validation=False,
        margin_rate_pct=Decimal("0"),
    )
    db_session.add_all([pro_group, open_group])
    await db_session.flush()
    consumer = await _buyer(db_session)
    family = await _buyer(db_session, open_group)
    validated = await _buyer(db_session, pro_group)

    async def kind(user: User, tax_id: str | None = None) -> CustomerKind:
        return await customer_kind_for(
            db_session, user_id=user.id, billing_tax_id=tax_id
        )

    assert await kind(consumer) is CustomerKind.CONSUMER
    assert await kind(consumer, "   ") is CustomerKind.CONSUMER
    assert await kind(consumer, "C12345") is CustomerKind.PROFESSIONAL
    assert await kind(family) is CustomerKind.CONSUMER
    assert await kind(validated) is CustomerKind.PROFESSIONAL
