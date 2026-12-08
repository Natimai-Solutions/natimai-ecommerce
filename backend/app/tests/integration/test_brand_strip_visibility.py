"""Integration tests (real DB): which brands the homepage brand strip shows,
in both modes, and the admin brand list explaining it per brand (shown, or
the first reason it is not) with the storefront's own product count."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import brand_pages
from app.api.routes.homepage import create_block, delete_block, get_homepage
from app.features.content.models import HomepageBlockWrite
from app.features.product.models.brand import Brand
from app.features.user.models.user import User
from app.tests.integration.test_brand_sheets import _product
from app.tests.integration.test_media_and_homepage import _admin, _fresh, _request

pytestmark = pytest.mark.asyncio

_LOGO = "https://cdn.example/logo.png"


async def _brands(session: AsyncSession) -> dict[str, uuid.UUID]:
    """Validated, shown brands unless said otherwise; ``ready``: products
    the storefront shows; ``raw``: products waiting for their content."""
    specs: list[tuple[Brand, int, int]] = [
        (Brand(name="Alpha", slug="alpha", image_url=_LOGO), 1, 0),
        # A logo, nothing on sale: the case the shop owner reported.
        (Brand(name="Beta", slug="beta", image_url=_LOGO), 0, 0),
        # Products, none of them ready for the storefront.
        (Brand(name="Gamma", slug="gamma", image_url=_LOGO), 0, 2),
        (Brand(name="Delta", slug="delta"), 2, 0),
        (Brand(name="Epsilon", slug="epsilon"), 1, 0),
        (Brand(name="Zeta", slug="zeta"), 1, 0),
        (Brand(name="Pending", slug="pending", is_validated=False), 1, 0),
        (Brand(name="Hidden", slug="hidden", is_active=False), 1, 0),
        (Brand(name="Nameless", slug=None), 1, 0),
    ]
    session.add_all([brand for brand, _ready, _raw in specs])
    await session.flush()
    for brand, ready, raw in specs:
        for i in range(ready + raw):
            product = _product(f"{brand.name} {i}", brand.name)
            product.brand_id = brand.id
            if i >= ready:
                # A synced line Icecat has not enriched yet: not shown.
                product.is_supplier_managed = True
                product.is_enriched = False
                product.published_without_enrichment = False
            session.add(product)
    ids = {brand.name: brand.id for brand, _ready, _raw in specs}
    await session.commit()
    return ids


async def _strip(session: AsyncSession, admin: User, **fields: Any) -> uuid.UUID:
    created = await create_block(
        HomepageBlockWrite.model_validate({"kind": "brand_strip", **fields}),
        _request(),
        session,
        await _fresh(session, admin),
    )
    return created.id


async def _shown(session: AsyncSession) -> list[str]:
    page = await get_homepage(_request(), session)
    strip = next(s for s in page.sections if s.kind == "brand_strip")
    return [b.slug for b in strip.brands or []]


async def _statuses(session: AsyncSession) -> dict[str, tuple[str, int, int]]:
    listing = await brand_pages.admin_list_brands(
        _request(),
        session,
        None,  # type: ignore[arg-type]
        q=None,
        to_validate=False,
    )
    return {
        b.name: (b.strip_status, b.product_count, b.storefront_product_count)
        for b in listing.data
    }


async def test_the_strip_and_the_admin_explanation_in_both_modes(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    ids = await _brands(db_session)

    # No strip on the homepage (a draft does not count).
    await _strip(db_session, admin, config={"mode": "auto", "limit": 3})
    assert await _statuses(db_session) == {
        "Alpha": ("no_live_strip", 1, 1),
        "Beta": ("no_storefront_product", 0, 0),
        # Two products in the admin, none on the storefront.
        "Gamma": ("no_storefront_product", 2, 0),
        "Delta": ("no_live_strip", 2, 2),
        "Epsilon": ("no_live_strip", 1, 1),
        "Zeta": ("no_live_strip", 1, 1),
        "Pending": ("not_validated", 1, 1),
        "Hidden": ("hidden", 1, 1),
        "Nameless": ("no_slug", 1, 1),
    }

    # Automatic: the logos first (never Beta nor Gamma), then by stock and
    # name, up to the limit.
    auto = await _strip(
        db_session, admin, is_published=True, config={"mode": "auto", "limit": 3}
    )
    assert await _shown(db_session) == ["alpha", "delta", "epsilon"]
    statuses = await _statuses(db_session)
    assert {name: s[0] for name, s in statuses.items()} == {
        "Alpha": "shown",
        "Beta": "no_storefront_product",
        "Gamma": "no_storefront_product",
        "Delta": "shown",
        "Epsilon": "shown",
        "Zeta": "beyond_limit",
        "Pending": "not_validated",
        "Hidden": "hidden",
        "Nameless": "no_slug",
    }

    # Chosen by hand: a brand without a product the storefront shows is left
    # out (an empty brand page is a dead end), as one still to validate.
    await delete_block(auto, db_session, await _fresh(db_session, admin))
    chosen = ["Beta", "Gamma", "Alpha", "Pending", "Zeta", "Delta", "Epsilon"]
    manual = await _strip(
        db_session,
        admin,
        is_published=True,
        config={"mode": "manual", "limit": 3},
        items=[{"brand_id": str(ids[name])} for name in chosen],
    )
    assert await _shown(db_session) == ["alpha", "zeta", "delta"]
    statuses = await _statuses(db_session)
    assert {name: s[0] for name, s in statuses.items()} == {
        "Alpha": "shown",
        "Beta": "no_storefront_product",
        "Gamma": "no_storefront_product",
        "Delta": "shown",
        # Chosen, after the strip is full.
        "Epsilon": "beyond_limit",
        "Zeta": "shown",
        "Pending": "not_validated",
        "Hidden": "hidden",
        "Nameless": "no_slug",
    }

    # Not in the list: the strip does not choose it.
    await delete_block(manual, db_session, await _fresh(db_session, admin))
    await _strip(
        db_session,
        admin,
        is_published=True,
        config={"mode": "manual", "limit": 3},
        items=[{"brand_id": str(ids["Alpha"])}],
    )
    statuses = await _statuses(db_session)
    assert (statuses["Alpha"][0], statuses["Epsilon"][0]) == ("shown", "not_chosen")
