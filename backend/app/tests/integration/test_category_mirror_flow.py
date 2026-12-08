"""Mirror categories (real database).

« Composants › SSD interne » is a mirror of « Stockage › SSD interne »: a
menu entry leading to the main category's page. What must hold:

* it carries the main category's name, yet the supplier sync never matches
  it, and holds no product, rule, promotion, tax or customs default;
* the storefront listing of « Composants » (and its sitemap entry) shows
  the main category's products; the mirror itself is never in the sitemap;
* nothing may make a listing contain itself (mirror of a mirror, mirror
  leading to its own branch, a move or a merge closing a loop), nor
  duplicate an entry its parent already shows;
* the main category cannot be deleted while mirrored; merging it moves
  its mirrors to the merge target; a mirror is deleted, never merged.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any, cast

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.admin_categories import (
    AdminCategoryCreate,
    AdminCategoryUpdate,
    MergeBody,
    create_category,
    delete_category,
    list_categories,
    merge_category,
    update_category,
)
from app.api.routes.category import category_sitemap
from app.api.routes.discount import router as discount_router
from app.core.errors import AppError
from app.features.discount.models import (
    DiscountCreate,
    DiscountTarget,
    DiscountType,
)
from app.features.product.crud.category import crud_category
from app.features.product.models.category import Category
from app.features.product.models.product import PricingMode, Product, ProductUpdate
from app.features.product.services.category_tree import (
    product_in_category_condition,
    product_in_navigation_condition,
)
from app.features.product.services.product_update import apply_product_update
from app.features.user.models.user import User


async def _admin(session: AsyncSession) -> User:
    admin = User(
        email=f"admin+{uuid.uuid4().hex[:8]}@test.local",
        is_superuser=True,
        is_active=True,
        hashed_password="x",
    )
    session.add(admin)
    await session.flush()
    return admin


async def _fresh(session: AsyncSession, admin: User) -> Any:
    # Each route commits, which expires the admin row: read it again.
    await session.refresh(admin)
    return cast(Any, admin)


async def _category(
    session: AsyncSession, name: str, parent: Category | None = None
) -> Category:
    category = Category(
        name=f"{name} {uuid.uuid4().hex[:6]}",
        parent_id=parent.id if parent else None,
        is_active=True,
    )
    session.add(category)
    await session.flush()
    return category


def _product(name: str, category_id: uuid.UUID) -> Product:
    return Product(
        name=name,
        description="article de test",
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal("10000"),
        supplier_quantity=Decimal("3"),
        is_enriched=True,
        category_id=category_id,
    )


async def _tree(session: AsyncSession) -> dict[str, Category]:
    stockage = await _category(session, "Stockage")
    ssd = await _category(session, "SSD interne", stockage)
    nvme = await _category(session, "NVMe", ssd)
    composants = await _category(session, "Composants")
    ssd.display_name = "SSD internes"
    ssd.translations = {"en": {"display_name": "Internal SSDs"}}
    session.add(ssd)
    await session.flush()
    return {"stockage": stockage, "ssd": ssd, "nvme": nvme, "composants": composants}


async def _mirror(
    session: AsyncSession, admin: User, parent: uuid.UUID, target: uuid.UUID
) -> Any:
    return await create_category(
        AdminCategoryCreate(name="ignored", parent_id=parent, mirror_of_id=target),
        session,
        await _fresh(session, admin),
    )


async def _refused(call: Any, code: str) -> AppError:
    with pytest.raises(AppError) as excinfo:
        await call
    assert excinfo.value.code == code, excinfo.value.code
    return excinfo.value


@pytest.mark.asyncio
async def test_a_mirror_takes_its_main_category_name_and_title_but_never_its_products(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    t = await _tree(db_session)
    ids = {k: v.id for k, v in t.items()}
    ssd_name = t["ssd"].name

    mirror = await _mirror(db_session, admin, ids["composants"], ids["ssd"])

    assert mirror.mirror_of_id == ids["ssd"]
    assert mirror.name == ssd_name
    assert mirror.title == "SSD internes"
    assert mirror.translations["en"]["display_name"] == "Internal SSDs"
    assert mirror.mirror_of_path[-1] == "SSD internes"
    assert mirror.inherited_margin_rate_pct is None
    listed = {
        item.id: item
        for item in (
            await list_categories(db_session, await _fresh(db_session, admin))
        ).data
    }
    assert listed[ids["ssd"]].mirror_count == 1

    # The supplier sync resolves the name to the main category, never to
    # the mirror (any order of the rows).
    for _ in range(3):
        found, created = await crud_category.get_or_create_by_name(
            db_session, name=ssd_name.upper()
        )
        assert (found.id, created) == (ids["ssd"], False)

    # A product, a promotion, a tax or customs default: never on a mirror.
    product = _product("SSD 1 To", ids["nvme"])
    db_session.add(product)
    await db_session.commit()
    await db_session.refresh(product)
    await _refused(
        apply_product_update(
            db_session,
            product,
            ProductUpdate(category_id=mirror.id),
            await _fresh(db_session, admin),
        ),
        "category.mirror.not_assignable",
    )
    await _refused(
        discount_router.check_write(
            cast(Any, db_session),
            DiscountCreate(
                name="Promo miroir",
                discount_type=DiscountType.PROMOTION,
                percentage=Decimal("10"),
                target=DiscountTarget.CATEGORY,
                category_id=mirror.id,
            ),
        ),
        "category.mirror.not_assignable",
    )
    await _refused(
        update_category(
            mirror.id,
            AdminCategoryUpdate(default_margin_rate_pct=Decimal("30")),
            db_session,
            await _fresh(db_session, admin),
        ),
        "category.mirror.not_editable",
    )
    await _refused(
        update_category(
            ids["composants"],
            AdminCategoryUpdate(suggested_category_ids=[mirror.id]),
            db_session,
            await _fresh(db_session, admin),
        ),
        "category.mirror.not_assignable",
    )
    # Its own title stays editable.
    renamed = await update_category(
        mirror.id,
        AdminCategoryUpdate(display_name="SSD"),
        db_session,
        await _fresh(db_session, admin),
    )
    assert renamed.title == "SSD"


@pytest.mark.asyncio
async def test_the_storefront_lists_the_main_category_through_its_mirror(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    t = await _tree(db_session)
    ids = {k: v.id for k, v in t.items()}
    other = await _category(db_session, "Écrans")
    other_id = other.id
    in_nvme = _product("SSD NVMe", ids["nvme"])
    elsewhere = _product("Écran", other_id)
    db_session.add_all([in_nvme, elsewhere])
    await db_session.flush()
    nvme_product, other_product = in_nvme.id, elsewhere.id
    await db_session.commit()
    mirror = await _mirror(db_session, admin, ids["composants"], ids["ssd"])

    async def listed(condition: Any) -> set[uuid.UUID]:
        rows = await db_session.exec(select(Product.id).where(condition))
        return set(rows.all()) & {nvme_product, other_product}

    assert await listed(product_in_navigation_condition(ids["composants"])) == {
        nvme_product
    }
    assert await listed(product_in_navigation_condition(mirror.id)) == {nvme_product}
    # The strict tree (repricing, AI selections) does not follow it.
    assert await listed(product_in_category_condition(ids["composants"])) == set()

    entries = {entry.id for entry in await category_sitemap(db_session)}
    assert ids["composants"] in entries
    assert ids["ssd"] in entries
    assert mirror.id not in entries


@pytest.mark.asyncio
async def test_no_mirror_may_loop_or_duplicate_an_entry(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    t = await _tree(db_session)
    ids = {k: v.id for k, v in t.items()}
    await db_session.commit()
    mirror = await _mirror(db_session, admin, ids["composants"], ids["ssd"])

    async def create(**fields: Any) -> Any:
        return await create_category(
            AdminCategoryCreate(name="Miroir test", **fields),
            db_session,
            await _fresh(db_session, admin),
        )

    await _refused(
        create(parent_id=ids["stockage"], mirror_of_id=mirror.id),
        "category.mirror.target_invalid",
    )
    await _refused(create(mirror_of_id=ids["ssd"]), "category.mirror.parent_required")
    # « Stockage » already lists its SSDs; « Composants » already has one.
    await _refused(
        create(parent_id=ids["stockage"], mirror_of_id=ids["ssd"]),
        "category.mirror.redundant",
    )
    await _refused(
        create(parent_id=ids["composants"], mirror_of_id=ids["ssd"]),
        "category.mirror.redundant",
    )
    # Under « NVMe », leading back to « Stockage »: the page would list itself.
    await _refused(
        create(parent_id=ids["nvme"], mirror_of_id=ids["stockage"]),
        "category.mirror.cycle",
    )
    # No subcategory under a mirror.
    await _refused(create(parent_id=mirror.id), "category.parent.mirror")
    # Moving « Composants » below the SSDs closes a loop through the mirror.
    await _refused(
        update_category(
            ids["composants"],
            AdminCategoryUpdate(parent_id=ids["nvme"]),
            db_session,
            await _fresh(db_session, admin),
        ),
        "category.mirror.cycle",
    )
    # Moving the mirror under « Stockage » would duplicate the entry.
    await _refused(
        update_category(
            mirror.id,
            AdminCategoryUpdate(parent_id=ids["stockage"]),
            db_session,
            await _fresh(db_session, admin),
        ),
        "category.mirror.redundant",
    )


@pytest.mark.asyncio
async def test_a_mirrored_category_is_kept_merged_with_its_mirrors_and_never_into_one(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    t = await _tree(db_session)
    ids = {k: v.id for k, v in t.items()}
    disques = await _category(db_session, "Disques")
    peripheriques = await _category(db_session, "Périphériques")
    disques_id, peripheriques_id = disques.id, peripheriques.id
    await db_session.commit()
    mirror = await _mirror(db_session, admin, ids["composants"], ids["ssd"])

    error = await _refused(
        delete_category(ids["ssd"], db_session, await _fresh(db_session, admin)),
        "category.delete.in_use",
    )
    assert error.details["usage"]["mirrors"] == 1
    for source, target in ((mirror.id, disques_id), (disques_id, mirror.id)):
        await _refused(
            merge_category(
                source,
                MergeBody(target_id=target),
                db_session,
                await _fresh(db_session, admin),
            ),
            "category.merge.mirror",
        )
    # Merged into « Composants », the SSDs would be listed twice there.
    await _refused(
        merge_category(
            ids["ssd"],
            MergeBody(target_id=ids["composants"]),
            db_session,
            await _fresh(db_session, admin),
        ),
        "category.mirror.redundant",
    )

    await merge_category(
        ids["ssd"],
        MergeBody(target_id=peripheriques_id),
        db_session,
        await _fresh(db_session, admin),
    )
    moved = await db_session.get(Category, mirror.id)
    assert moved is not None
    await db_session.refresh(moved)
    assert moved.mirror_of_id == peripheriques_id

    # A mirror goes away freely; then its main category can too.
    response = await delete_category(
        mirror.id, db_session, await _fresh(db_session, admin)
    )
    assert response.status_code == 204
    await db_session.refresh(admin)
    assert await db_session.get(Category, mirror.id) is None


@pytest.mark.asyncio
async def test_a_move_may_not_put_a_mirrored_category_next_to_its_mirror(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    t = await _tree(db_session)
    ids = {k: v.id for k, v in t.items()}
    a = await _category(db_session, "A")
    b = await _category(db_session, "B")
    a_id, b_id = a.id, b.id
    await db_session.commit()
    await _mirror(db_session, admin, ids["composants"], ids["ssd"])

    # The main category, or the branch holding it, under its mirror's parent.
    for moved in ("ssd", "stockage"):
        await _refused(
            update_category(
                ids[moved],
                AdminCategoryUpdate(parent_id=ids["composants"]),
                db_session,
                await _fresh(db_session, admin),
            ),
            "category.mirror.redundant",
        )
    # Ordinary moves and merges elsewhere are not concerned.
    await update_category(
        ids["nvme"],
        AdminCategoryUpdate(parent_id=ids["stockage"]),
        db_session,
        await _fresh(db_session, admin),
    )
    await merge_category(
        a_id, MergeBody(target_id=b_id), db_session, await _fresh(db_session, admin)
    )
