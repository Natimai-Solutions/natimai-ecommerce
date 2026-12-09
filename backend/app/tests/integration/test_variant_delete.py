"""Deleting a variant for good (12/2026), on a real database: only a variant
with no history goes, and what only served it goes with it."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.admin_product import (
    VariantCreateRequest,
    admin_create_product,
    admin_create_variant,
    admin_deactivate_variant,
    admin_delete_variant,
    admin_reactivate_variant,
)
from app.core.errors import AppError
from app.features.cart.models.cart import Cart, CartItem
from app.features.inventory.models.inventory import Inventory
from app.features.inventory.models.stock_movement import InventoryStockMovement
from app.features.order.models.order import Order
from app.features.order.models.order_line import OrderLine
from app.features.order.models.order_status import OrderStatus
from app.features.product.models.product import PricingMode, Product, ProductCreate
from app.features.product.services.variant_options import register_options
from app.features.user.models.user import User


async def _admin(session: AsyncSession) -> User:
    admin = User(
        email=f"admin+{uuid.uuid4().hex[:6]}@test.local",
        is_active=True,
        is_superuser=True,
        hashed_password="x",
    )
    session.add(admin)
    await session.flush()
    return admin


async def _fresh(session: AsyncSession, user: User) -> User:
    await session.refresh(user)
    return user


async def _setup(session: AsyncSession) -> tuple[User, uuid.UUID, uuid.UUID, uuid.UUID]:
    """An admin, a parent and two retired variants (S and M)."""
    admin = await _admin(session)
    for size in ("S", "M"):
        await register_options(session, {"Taille": size})
    parent = await admin_create_product(
        session=session,
        current_user=admin,
        payload=ProductCreate(
            name="Tee", pricing_mode=PricingMode.FIXED, base_price=Decimal("1000")
        ),
    )
    parent_id = parent.id
    ids = []
    for size in ("S", "M"):
        variant = await admin_create_variant(
            session=session,
            current_user=await _fresh(session, admin),
            product_id=parent_id,
            payload=VariantCreateRequest(
                options={"Taille": size}, base_price=Decimal("1500")
            ),
        )
        ids.append(variant.id)
    for variant_id in ids:
        await admin_deactivate_variant(
            session=session,
            current_user=await _fresh(session, admin),
            product_id=parent_id,
            variant_id=variant_id,
        )
    return admin, parent_id, ids[0], ids[1]


async def _delete(
    session: AsyncSession, admin: User, parent_id: uuid.UUID, variant_id: uuid.UUID
) -> None:
    await admin_delete_variant(
        session=session,
        _current_user=await _fresh(session, admin),
        product_id=parent_id,
        variant_id=variant_id,
    )


@pytest.mark.asyncio
async def test_a_variant_without_history_is_deleted_with_what_served_it(
    db_session: AsyncSession,
) -> None:
    admin, parent_id, small_id, medium_id = await _setup(db_session)
    cart = Cart()
    db_session.add(cart)
    await db_session.flush()
    db_session.add_all(
        [
            CartItem(
                cart_id=cart.id,
                product_id=small_id,
                quantity=1,
                unit_price=Decimal("1500"),
            ),
            Inventory(product_id=small_id, quantity=Decimal("0")),
        ]
    )
    await db_session.commit()

    await _delete(db_session, admin, parent_id, small_id)

    assert await db_session.get(Product, small_id) is None
    for model in (CartItem, Inventory):
        rows = (
            await db_session.exec(
                select(model).where(col(model.product_id) == small_id)
            )
        ).all()
        assert rows == []
    assert await db_session.get(Product, medium_id) is not None

    await _delete(db_session, admin, parent_id, medium_id)
    parent = await db_session.get(Product, parent_id)
    assert parent is not None
    await db_session.refresh(parent)
    # The last variant gone: the parent is a plain product again.
    assert parent.has_variants is False


@pytest.mark.asyncio
async def test_an_ordered_or_stocked_variant_is_kept(db_session: AsyncSession) -> None:
    admin, parent_id, small_id, medium_id = await _setup(db_session)
    buyer = User(
        email=f"buyer+{uuid.uuid4().hex[:6]}@test.local",
        is_active=True,
        hashed_password="x",
    )
    status = OrderStatus(name=f"Paid {uuid.uuid4().hex[:4]}")
    db_session.add_all([buyer, status])
    await db_session.flush()
    order = Order(
        user_id=buyer.id,
        order_status_id=status.id,
        order_number=f"CMD-{uuid.uuid4().hex[:6]}",
        total_amount=Decimal("1500"),
    )
    db_session.add(order)
    await db_session.flush()
    db_session.add_all(
        [
            OrderLine(
                order_id=order.id,
                product_id=small_id,
                quantity=1,
                unit_price=Decimal("1500"),
            ),
            Inventory(product_id=medium_id, quantity=Decimal("3")),
        ]
    )
    await db_session.commit()

    with pytest.raises(AppError) as ordered:
        await _delete(db_session, admin, parent_id, small_id)
    assert ordered.value.code == "product.variant.delete.blocked"
    assert ordered.value.details == {"reasons": ["ordered"]}
    with pytest.raises(AppError) as stocked:
        await _delete(db_session, admin, parent_id, medium_id)
    assert stocked.value.details == {"reasons": ["stock"]}
    assert await db_session.get(Product, small_id) is not None
    assert await db_session.get(Product, medium_id) is not None

    # Another product's variant is not found here.
    with pytest.raises(AppError) as elsewhere:
        await _delete(db_session, admin, uuid.uuid4(), small_id)
    assert elsewhere.value.status_code == 404


@pytest.mark.asyncio
async def test_stock_history_or_an_active_variant_blocks_the_delete(
    db_session: AsyncSession,
) -> None:
    admin, parent_id, small_id, medium_id = await _setup(db_session)
    # Stock back to zero, but its movements are the audited history.
    db_session.add_all(
        [
            Inventory(product_id=small_id, quantity=Decimal("0")),
            InventoryStockMovement(
                movement_type="adjustment",
                reference_type="manual",
                product_id=small_id,
                quantity=Decimal("5"),
            ),
            InventoryStockMovement(
                movement_type="adjustment",
                reference_type="manual",
                product_id=small_id,
                quantity=Decimal("-5"),
            ),
        ]
    )
    await db_session.commit()
    with pytest.raises(AppError) as moved:
        await _delete(db_session, admin, parent_id, small_id)
    assert moved.value.details == {"reasons": ["stock"]}

    # A variant on sale is retired first.
    await admin_reactivate_variant(
        session=db_session,
        current_user=await _fresh(db_session, admin),
        product_id=parent_id,
        variant_id=medium_id,
    )
    with pytest.raises(AppError) as active:
        await _delete(db_session, admin, parent_id, medium_id)
    assert active.value.code == "product.variant.delete.active"
    assert await db_session.get(Product, medium_id) is not None
