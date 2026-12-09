"""Deleting a category nothing uses (real database).

What must hold: an unused category goes away for good and its name is free
again; anything still attached (a product, a sub-category, a category merged
into it, a characteristic scoped to it) refuses the deletion and leaves the
row untouched; a merged category stays, since its row is what still sends
its supplier name to the target.
"""

from __future__ import annotations

import uuid
from typing import Any, cast

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.admin_categories import (
    AdminCategoryCreate,
    MergeBody,
    create_category,
    delete_category,
    merge_category,
)
from app.core.errors import AppError
from app.features.blog.models import BlogPost
from app.features.content.models import HomepageBlock
from app.features.product.models.category import Category
from app.features.product.models.product import Product
from app.features.product.models.product_link import CategoryLink
from app.features.product.models.spec_definition import SpecDefinition
from app.features.user.models.user import User


async def _seed_admin(session: AsyncSession) -> User:
    admin = User(
        email=f"admin+{uuid.uuid4().hex[:8]}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    session.add(admin)
    await session.flush()
    return admin


async def _category(session: AsyncSession, name: str, **fields: Any) -> Category:
    category = Category(name=name, is_active=True, **fields)
    session.add(category)
    await session.flush()
    return category


async def _refused(
    session: AsyncSession, category_id: uuid.UUID, admin: User
) -> AppError:
    with pytest.raises(AppError) as excinfo:
        await delete_category(category_id, session, cast(Any, admin))
    assert excinfo.value.status_code == 409
    assert await session.get(Category, category_id) is not None
    return excinfo.value


@pytest.mark.asyncio
async def test_unused_category_is_deleted_and_its_name_is_free_again(
    db_session: AsyncSession,
) -> None:
    admin = await _seed_admin(db_session)
    created = await create_category(
        AdminCategoryCreate(name="Imprimentes"), db_session, cast(Any, admin)
    )

    # Each route commits, which expires the admin row: read it again.
    await db_session.refresh(admin)
    response = await delete_category(created.id, db_session, cast(Any, admin))
    assert response.status_code == 204
    await db_session.refresh(admin)
    assert await db_session.get(Category, created.id) is None

    # The name no longer conflicts: the category can be created again.
    again = await create_category(
        AdminCategoryCreate(name="Imprimentes"), db_session, cast(Any, admin)
    )
    assert again.id != created.id


@pytest.mark.asyncio
async def test_category_with_products_or_children_is_kept(
    db_session: AsyncSession,
) -> None:
    admin = await _seed_admin(db_session)
    with_product = await _category(db_session, "Réseau")
    db_session.add(Product(name="Switch", category_id=with_product.id))
    parent = await _category(db_session, "Stockage")
    await _category(db_session, "SSD", parent_id=parent.id)
    await db_session.flush()

    error = await _refused(db_session, with_product.id, admin)
    assert error.code == "category.delete.in_use"
    assert error.details["usage"] == {"products": 1}

    error = await _refused(db_session, parent.id, admin)
    assert error.details["usage"] == {"subcategories": 1}


@pytest.mark.asyncio
async def test_scoped_characteristic_keeps_the_category(
    db_session: AsyncSession,
) -> None:
    """Emptying a characteristic's scope would apply it to every category."""
    admin = await _seed_admin(db_session)
    category = await _category(db_session, "Écrans")
    db_session.add(
        SpecDefinition(
            key=f"diag_{uuid.uuid4().hex[:6]}",
            label_fr="Diagonale",
            type="numeric",
            category_ids=[str(category.id)],
        )
    )
    await db_session.flush()

    error = await _refused(db_session, category.id, admin)
    assert error.details["usage"] == {"spec_definitions": 1}


@pytest.mark.asyncio
async def test_merged_category_and_its_target_are_kept(
    db_session: AsyncSession,
) -> None:
    admin = await _seed_admin(db_session)
    source = await _category(db_session, "NOTEBOOKS")
    target = await _category(db_session, "Ordinateurs portables")
    source_id, target_id = source.id, target.id
    await merge_category(
        source_id, MergeBody(target_id=target_id), db_session, cast(Any, admin)
    )

    error = await _refused(db_session, source_id, admin)
    assert error.code == "category.delete.merged"

    error = await _refused(db_session, target_id, admin)
    assert error.details["usage"] == {"merged_categories": 1}


@pytest.mark.asyncio
async def test_suggestions_blog_articles_and_home_collections_keep_the_category(
    db_session: AsyncSession,
) -> None:
    """References a cascade or a SET NULL would drop without a word: another
    category suggesting it, a blog article filed in it, a home page
    « category » collection (its id in the section's JSON config)."""
    admin = await _seed_admin(db_session)
    category = await _category(db_session, "Écrans")
    other = await _category(db_session, "PC fixes")
    db_session.add_all(
        [
            CategoryLink(category_id=other.id, suggested_category_id=category.id),
            BlogPost(
                slug=f"guide-{uuid.uuid4().hex[:6]}",
                kind="guide",
                title="Choisir un écran",
                category_id=category.id,
            ),
            HomepageBlock(
                kind="collection",
                config={"source": "category", "category_id": str(category.id)},
            ),
        ]
    )
    await db_session.flush()

    error = await _refused(db_session, category.id, admin)
    assert error.details["usage"] == {
        "suggested_by": 1,
        "blog_posts": 1,
        "homepage_sections": 1,
    }


@pytest.mark.asyncio
async def test_its_own_suggestions_go_with_the_category(
    db_session: AsyncSession,
) -> None:
    """The categories it suggests are its own setting: no reason to refuse."""
    admin = await _seed_admin(db_session)
    category = await _category(db_session, "Claviers")
    other = await _category(db_session, "Souris")
    db_session.add(
        CategoryLink(category_id=category.id, suggested_category_id=other.id)
    )
    await db_session.flush()
    category_id = category.id

    await delete_category(category_id, db_session, cast(Any, admin))
    assert await db_session.get(Category, category_id) is None
