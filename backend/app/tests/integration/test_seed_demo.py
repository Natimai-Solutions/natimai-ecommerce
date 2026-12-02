"""The demo seed keeps a parent that is only a shop entry as such."""

from __future__ import annotations

import pytest
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.models import Product
from app.scripts.seed_demo import DEFAULT_FIXTURE, load_fixture, seed

pytestmark = pytest.mark.asyncio


async def test_demo_parents_are_shop_entries_unless_the_fixture_says_so(
    db_session: AsyncSession,
) -> None:
    """The model's default (a base product orderable as is) never applies to
    the demo: DEMO-NB-010 has no stock of its own, the customer picks a
    variant."""
    fixture = load_fixture(DEFAULT_FIXTURE)
    await seed(db_session, fixture)
    parents = (
        await db_session.exec(
            select(Product).where(col(Product.has_variants).is_(True))
        )
    ).all()
    assert parents
    expected = {
        spec["sku"]: bool(spec.get("variants_optional", False))
        for spec in fixture["products"]
        if spec.get("has_variants")
    }
    assert {p.supplier_sku: p.variants_optional for p in parents} == expected
    assert expected["DEMO-NB-010"] is False
