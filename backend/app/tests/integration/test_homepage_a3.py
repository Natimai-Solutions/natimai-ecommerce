"""Integration tests (real DB): the homepage sections of lot A3 (chantier
accueil et messagerie, R4 to R7) — the announcement above every page, the
reassurance band, the brand strip and the free content block."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.homepage import (
    create_block,
    get_announcement,
    get_homepage,
    list_blocks,
)
from app.core.errors import AppError
from app.features.content.models import HomepageBlockWrite
from app.features.product.models.brand import Brand
from app.features.user.models.user import User
from app.tests.integration.test_brand_sheets import _product
from app.tests.integration.test_media_and_homepage import _admin, _fresh, _request

pytestmark = pytest.mark.asyncio


async def _create(session: AsyncSession, admin: User, **fields: Any) -> uuid.UUID:
    created = await create_block(
        HomepageBlockWrite.model_validate({"is_published": True, **fields}),
        _request(),
        session,
        await _fresh(session, admin),
    )
    return created.id


async def _refused(session: AsyncSession, admin: User, **fields: Any) -> AppError:
    with pytest.raises(AppError) as refused:
        await _create(session, admin, **fields)
    return refused.value


async def test_one_announcement_for_everyone_outside_the_sections(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    await _create(
        db_session,
        admin,
        kind="announcement",
        title="Départ bateau le 3/12 : commandez avant le 28/11",
        cta_label="Voir",
        cta_link="/catalogue",
    )
    shown = await get_announcement(_request(), db_session)
    assert shown is not None and shown.title.startswith("Départ bateau")
    # Not a homepage section: it is above the header of every page.
    page = await get_homepage(_request(), db_session)
    assert all(s.kind != "announcement" for s in page.sections)

    second = await _refused(db_session, admin, kind="announcement", title="Soldes")
    assert second.code == "homepage.announcement.conflict"
    narrowed = await _refused(
        db_session,
        admin,
        kind="announcement",
        title="Clients",
        is_published=False,
        audience={"scope": "customer"},
    )
    assert narrowed.code == "homepage.audience"


async def test_reassurance_band_closed_icons_and_safe_links(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    items = [
        {
            "icon": "boat",
            "text": "Livraison dans les îles",
            "translations": {"en": "Island delivery"},
        },
        {"icon": "chat", "text": "Un conseiller vous répond", "link": "/contact"},
    ]
    await _create(db_session, admin, kind="reassurance", config={"items": items})
    page = await get_homepage(_request(), db_session)
    band = next(s for s in page.sections if s.kind == "reassurance")
    assert band.reassurance is not None
    assert [r.icon for r in band.reassurance] == ["boat", "chat"]
    assert band.reassurance[1].link == "/contact"

    for bad in (
        [{"icon": "skull", "text": "x"}, items[1]],
        [items[0], {"icon": "chat", "text": "x", "link": "/\\\\evil.example"}],
        [items[0], {"icon": "chat", "text": "x", "link": "javascript:alert(1)"}],
        [items[0]],
    ):
        refused = await _refused(
            db_session, admin, kind="reassurance", config={"items": bad}
        )
        assert refused.code == "homepage.config"
    # The same rule guards the call-to-action of every section.
    link = await _refused(
        db_session, admin, kind="banner", title="B", cta_link="/\\\\evil.example"
    )
    assert link.code == "homepage.link"


async def test_brand_strip_and_rich_text(db_session: AsyncSession) -> None:
    admin = await _admin(db_session)
    shown = Brand(name="Asus", slug="asus", image_url="https://cdn.example/asus.png")
    pending = Brand(
        name="Inconnue",
        slug="inconnue",
        image_url="https://cdn.example/x.png",
        is_validated=False,
    )
    db_session.add_all([shown, pending])
    await db_session.flush()
    # A brand page is linked only with a product to show (manual mode too).
    for brand in (shown, pending):
        product = _product(f"{brand.name} 1", brand.name)
        product.brand_id = brand.id
        db_session.add(product)
    ids = [shown.id, pending.id]
    await db_session.commit()

    await _create(
        db_session,
        admin,
        kind="brand_strip",
        config={"mode": "manual"},
        items=[{"brand_id": str(i)} for i in ids],
    )
    await _create(
        db_session,
        admin,
        kind="rich_text",
        body_html="<p>Notre boutique à <strong>Papeete</strong>.</p>",
        config={"image_side": "left"},
    )
    page = await get_homepage(_request(), db_session)
    strip = next(s for s in page.sections if s.kind == "brand_strip")
    # A brand still to validate never shows on the shop.
    assert strip.brands is not None and [b.slug for b in strip.brands] == ["asus"]
    text = next(s for s in page.sections if s.kind == "rich_text")
    assert text.body_html and "Papeete" in text.body_html

    admin_view = await list_blocks(
        _request(), db_session, await _fresh(db_session, admin)
    )
    listed = next(s for s in admin_view if s.kind == "brand_strip")
    assert [i.name for i in listed.items] == ["Asus", "Inconnue"]

    empty = await _refused(db_session, admin, kind="rich_text", body_html="  ")
    assert empty.code == "homepage.body"


async def test_a_stored_setting_that_no_longer_passes_never_breaks_the_page(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A language removed from the offered ones, a setting left by a
    rollback: the page and the admin screen still load (they answered 500)."""
    from app.features.content import homepage_sections
    from app.features.content.models import HomepageBlock

    admin = await _admin(db_session)
    items = [
        {"icon": "boat", "text": "Livraison", "translations": {"en": "Delivery"}},
        {"icon": "chat", "text": "Conseil"},
    ]
    await _create(db_session, admin, kind="reassurance", config={"items": items})
    db_session.add(
        HomepageBlock(
            kind="featured",
            is_published=True,
            config={"limit": 4, "dropped_by_a_rollback": True},
        )
    )
    await db_session.commit()

    # English is no longer offered.
    monkeypatch.setattr(homepage_sections, "offered_locales", lambda: ["fr"])
    page = await get_homepage(_request(), db_session)
    band = next(s for s in page.sections if s.kind == "reassurance")
    assert [r.text for r in band.reassurance or []] == ["Livraison", "Conseil"]
    assert any(s.kind == "featured" for s in page.sections)
    listed = await list_blocks(_request(), db_session, await _fresh(db_session, admin))
    assert {s.kind for s in listed} >= {"reassurance", "featured"}

    # Settings beyond repair: that section is left out, the page stays up.
    broken = next(
        b
        for b in (await db_session.exec(select(HomepageBlock))).all()
        if b.kind == "reassurance"
    )
    broken.config = {"items": [{"icon": "skull", "text": "x"}]}
    db_session.add(broken)
    await db_session.commit()
    page = await get_homepage(_request(), db_session)
    assert all(s.kind != "reassurance" for s in page.sections)


async def test_brand_selection_layout_and_chosen_category_extras(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R2 / R3 leftovers: a selection by brand, a carousel layout, a chosen
    category with its own image and a translated label."""
    from decimal import Decimal

    from app.features.content.homepage_collections import collection_products
    from app.features.media.models import MediaAsset
    from app.features.product.models.category import Category
    from app.features.product.models.product import PricingMode, Product

    admin = await _admin(db_session)
    hp = Brand(name="HP", slug="hp")
    network = Category(name="Réseau")
    picture = MediaAsset(
        kind="homepage",
        original_filename="reseau.webp",
        width=800,
        height=600,
        size_bytes=1,
        variants=[{"width": 800, "height": 600, "key": "x/800.webp"}],
    )
    db_session.add_all([hp, network, picture])
    await db_session.flush()
    laptop = Product(
        name="Portable HP",
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal("1000"),
        is_enriched=True,
        weight=1.0,
        customs_rate_pct=Decimal("0"),
        brand_id=hp.id,
    )
    db_session.add(laptop)
    ids = {"hp": hp.id, "network": network.id, "picture": picture.id}
    await db_session.commit()

    selection = await create_block(
        HomepageBlockWrite.model_validate(
            {
                "kind": "collection",
                "title": "Tout HP",
                "is_published": True,
                "config": {
                    "source": "brand",
                    "brand_id": str(ids["hp"]),
                    "layout": "carousel",
                },
            }
        ),
        _request(),
        db_session,
        await _fresh(db_session, admin),
    )
    assert selection.config["layout"] == "carousel"
    found = await collection_products(db_session, selection.id, selection.config)
    assert [p.name for p in found] == ["Portable HP"]
    refused = await _refused(
        db_session, admin, kind="collection", title="x", config={"source": "brand"}
    )
    assert refused.code == "homepage.config"

    await _create(
        db_session,
        admin,
        kind="categories",
        config={"mode": "manual"},
        items=[
            {
                "category_id": str(ids["network"]),
                "label": "Wifi et réseau",
                "translations": {"en": "Wifi & networking"},
                "media_id": str(ids["picture"]),
            }
        ],
    )
    monkeypatch.setattr("app.api.routes.homepage.request_locale", lambda: "en")
    page = await get_homepage(_request(), db_session)
    tiles = next(s for s in page.sections if s.kind == "categories").categories or []
    assert tiles[0].title == "Wifi & networking"
    assert tiles[0].image_url and "800" in tiles[0].image_url
