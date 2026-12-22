"""The shared factories (``app.tests.factories``) against the real schema:
every one saves a row the database accepts, two calls never collide, and
``bearer`` signs its user in."""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.deps import get_current_user
from app.tests import factories

pytestmark = pytest.mark.asyncio


async def test_every_factory_saves_a_row(db_session: AsyncSession) -> None:
    session = db_session
    user = await factories.make_user(session)
    product = await factories.make_product(session)
    order = await factories.make_order(session, user, lines=[(product, 2)])
    cart = await factories.make_cart(session, user)
    conversation = await factories.make_conversation(session, user)
    rows: list[Any] = [
        user,
        await factories.make_admin(session),
        await factories.make_staff(session, "customer_service"),
        product,
        await factories.make_category(
            session, parent=await factories.make_category(session)
        ),
        await factories.make_brand(session),
        await factories.make_inventory(session, product),
        await factories.make_price_group(session),
        await factories.make_tax_rate(session),
        await factories.make_supplier(session),
        await factories.make_departure(session),
        await factories.make_address(session, user),
        order,
        await factories.make_payment(session, order),
        cart,
        await factories.make_cart_item(session, cart, product),
        await factories.make_cart(session),
        conversation,
        await factories.make_return(session, order),
        await factories.make_quote(session, user),
        await factories.make_stock_alert(session, user, product),
        await factories.make_wishlist(session, user),
        await factories.make_review(session, user, product),
    ]
    scenario = await factories.seed_shipping_scenario(session)
    ids = [row.id for row in rows]
    total, price = order.total_amount, product.base_price
    await session.commit()

    assert None not in ids
    assert len(scenario.tracking_ids) == 2
    assert total == 2 * price


async def test_statuses_are_shared(db_session: AsyncSession) -> None:
    first = await factories.order_status(db_session, "Delivered")
    assert (await factories.order_status(db_session, "Delivered")).id == first.id
    paid = await factories.payment_status(db_session)
    assert (await factories.payment_status(db_session)).id == paid.id
    leg = await factories.status_definition(db_session, "route_tracking", "pending")
    assert (
        await factories.status_definition(db_session, "route_tracking", "pending")
    ).id == leg.id


async def test_two_rows_never_collide(db_session: AsyncSession) -> None:
    users = [await factories.make_user(db_session) for _ in range(2)]
    products = [await factories.make_product(db_session) for _ in range(2)]
    orders = [await factories.make_order(db_session, users[0]) for _ in range(2)]
    values: list[set[Any]] = [
        {user.email for user in users},
        {product.supplier_sku for product in products},
        {order.order_number for order in orders},
    ]
    await db_session.commit()

    assert all(len(distinct) == 2 for distinct in values)


async def test_the_bearer_token_signs_its_user_in(db_session: AsyncSession) -> None:
    user = await factories.make_user(db_session)
    user_id = user.id
    token = factories.bearer(user)["Authorization"].removeprefix("Bearer ")
    await db_session.commit()

    signed_in = await get_current_user(db_session, token)

    assert signed_in.id == user_id
