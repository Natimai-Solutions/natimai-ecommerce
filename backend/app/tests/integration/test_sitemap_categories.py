"""``GET /category/sitemap`` lists the category pages the storefront shows
with products in them, no more."""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.category import category_sitemap
from app.features.product.models.category import Category
from app.features.product.models.product import PricingMode, Product

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _product(name: str, category: Category, **overrides: object) -> Product:
    values: dict[str, object] = {
        "name": name,
        "description": "article de test",
        "pricing_mode": PricingMode.FIXED,
        "base_price": Decimal("10000"),
        "supplier_quantity": Decimal("3"),
        "is_enriched": True,
        "category_id": category.id,
    }
    values.update(overrides)
    return Product(**values)  # type: ignore[arg-type]


async def test_category_sitemap_lists_visible_categories_with_products(
    db_session: AsyncSession,
) -> None:
    old = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
    recent = datetime.datetime(2026, 11, 20, tzinfo=datetime.UTC)
    root = Category(name="Réseau sitemap", modify_at=old)
    db_session.add(root)
    await db_session.flush()
    child = Category(name="WiFi sitemap", parent_id=root.id, modify_at=old)
    empty = Category(name="Vide sitemap")
    only_hidden = Category(name="Cachés sitemap")
    switched_off = Category(name="Éteinte sitemap", is_admin_active=False)
    inactive = Category(name="Inactive sitemap", is_active=False)
    target = Category(name="Cible sitemap")
    db_session.add_all([child, empty, only_hidden, switched_off, inactive, target])
    await db_session.flush()
    merged = Category(name="Fusionnée sitemap", merged_into_id=target.id)
    # Shown under a hidden parent: the storefront lifts it to the first level.
    orphan = Category(name="Orpheline sitemap", parent_id=inactive.id)
    db_session.add_all([merged, orphan])
    await db_session.flush()
    db_session.add_all(
        [
            # In the child only: the root's page lists it too.
            _product("Borne sitemap", child, modify_at=recent),
            _product("Brouillon sitemap", only_hidden, is_draft=True),
            _product("Inactif sitemap", only_hidden, is_admin_active=False),
            _product("Produit éteinte sitemap", switched_off),
            _product("Produit inactive sitemap", inactive),
            _product("Produit fusionnée sitemap", merged),
            _product("Produit orpheline sitemap", orphan),
        ]
    )
    ids = {
        "root": root.id,
        "child": child.id,
        "empty": empty.id,
        "only_hidden": only_hidden.id,
        "switched_off": switched_off.id,
        "inactive": inactive.id,
        "merged": merged.id,
        "target": target.id,
        "orphan": orphan.id,
    }
    await db_session.commit()

    entries = {entry.id: entry for entry in await category_sitemap(db_session)}

    assert ids["root"] in entries
    assert ids["child"] in entries
    assert ids["orphan"] in entries
    for hidden in (
        "empty",
        "only_hidden",
        "switched_off",
        "inactive",
        "merged",
        "target",
    ):
        assert ids[hidden] not in entries, hidden
    # The page changed with its products: the later of the two dates.
    for key in ("root", "child"):
        stamp = entries[ids[key]].modify_at
        assert stamp is not None
        assert stamp.date() == recent.date()


async def test_product_slug_stays_in_source_language(db_session: AsyncSession) -> None:
    """An English read shows the English name, but the page keeps its one
    address: the slug of the source-language name."""
    from app.core import i18n
    from app.features.inventory.services.availability import (
        publish_with_availability,
    )

    category = Category(name="Slug sitemap")
    db_session.add(category)
    await db_session.flush()
    product = _product(
        "Écran de démonstration",
        category,
        translations={"en": {"name": "Demo screen"}},
    )
    db_session.add(product)
    await db_session.commit()
    await db_session.refresh(product)

    token = i18n.set_request_locale("en")
    try:
        [public] = await publish_with_availability(db_session, [product], customer=None)
    finally:
        i18n.reset_request_locale(token)
    assert public.name == "Demo screen"
    assert public.slug == "ecran-de-demonstration"
