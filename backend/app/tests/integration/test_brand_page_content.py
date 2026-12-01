"""Integration tests (real DB): the brand page presents and advises (lot A of
the brand and quote chantier) — long text and its translation, « Notre
sélection » in its order with who each model is for, a model the catalogue
no longer shows leaving the page by itself, and the admin's checks."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from fastapi import Response
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import brand_pages
from app.api.routes.brand_pages import (
    BrandHighlightsWrite,
    BrandHighlightWrite,
    BrandWrite,
)
from app.core.errors import AppError
from app.features.product.models.brand import Brand
from app.features.product.models.product import PricingMode, Product
from app.tasks.pricing_tasks import refresh_sale_prices

pytestmark = pytest.mark.asyncio


class _Request:
    class url:  # noqa: N801 - mimics starlette's request.url
        scheme = "http"
        netloc = "test"


ADMIN: Any = None  # the routes take the superuser only as a guard


def _nas(name: str, brand_id: uuid.UUID, price: str) -> Product:
    return Product(
        name=name,
        description="NAS de test",
        brand_id=brand_id,
        manufacturer="QNAP",
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal(price),
        supplier_name="tahiti",
        supplier_sku=f"sku-{uuid.uuid4().hex[:8]}",
        supplier_quantity=Decimal("5"),
        is_enriched=True,
    )


async def _seed(session: AsyncSession) -> tuple[uuid.UUID, list[uuid.UUID]]:
    brand = Brand(name="QNAP", slug="qnap", description="NAS et stockage réseau.")
    session.add(brand)
    await session.flush()
    rows = [
        _nas("TS-264", brand.id, "52000"),
        _nas("TS-464", brand.id, "98000"),
        _nas("TS-873A", brand.id, "245000"),
    ]
    session.add_all(rows)
    brand_id, ids = brand.id, [p.id for p in rows]
    await session.commit()
    await refresh_sale_prices(session)
    return brand_id, ids


async def _page(session: AsyncSession) -> brand_pages.BrandPageFull:
    return await brand_pages.get_brand_page(
        "qnap",
        _Request(),  # type: ignore[arg-type]
        Response(),
        session,
        None,
    )


async def test_the_page_shows_the_long_text_and_the_selection_in_order(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    brand_id, (small, medium, rack) = await _seed(db_session)
    await brand_pages.admin_update_brand(
        brand_id,
        BrandWrite(
            name="QNAP",
            slug="qnap",
            description="NAS et stockage réseau.",
            long_description="<p>Garantie constructeur internationale.</p>",
            translations={"en": {"long_description": "<p>International warranty.</p>"}},
        ),
        _Request(),  # type: ignore[arg-type]
        db_session,
        ADMIN,
    )
    saved = await brand_pages.admin_replace_highlights(
        brand_id,
        BrandHighlightsWrite(
            items=[
                BrandHighlightWrite(
                    product_id=medium,
                    label="PME, 20 postes",
                    pitch="Quatre baies, sauvegarde et partage.",
                    translations={"en": {"label": "SMB, 20 users"}},
                ),
                BrandHighlightWrite(product_id=small, label="TPE, 5 postes"),
            ]
        ),
        db_session,
        ADMIN,
    )
    assert [(h.product_name, h.visible) for h in saved] == [
        ("TS-464", True),
        ("TS-264", True),
    ]

    page = await _page(db_session)
    assert page.long_description == "<p>Garantie constructeur internationale.</p>"
    assert [(h.product.id, h.label) for h in page.highlights] == [
        (medium, "PME, 20 postes"),
        (small, "TPE, 5 postes"),
    ]
    assert page.highlights[0].pitch == "Quatre baies, sauvegarde et partage."
    assert Decimal(str(page.highlights[0].product.base_price)) == Decimal("98000")
    assert rack not in {h.product.id for h in page.highlights}

    monkeypatch.setattr(brand_pages, "request_locale", lambda: "en")
    english = await _page(db_session)
    assert english.long_description == "<p>International warranty.</p>"
    # A text not translated falls back to the source.
    assert [h.label for h in english.highlights] == ["SMB, 20 users", "TPE, 5 postes"]
    assert english.highlights[0].pitch == "Quatre baies, sauvegarde et partage."


async def test_a_model_the_catalogue_hides_leaves_the_selection(
    db_session: AsyncSession,
) -> None:
    brand_id, (small, medium, _rack) = await _seed(db_session)
    await brand_pages.admin_replace_highlights(
        brand_id,
        BrandHighlightsWrite(
            items=[
                BrandHighlightWrite(product_id=small),
                BrandHighlightWrite(product_id=medium),
            ]
        ),
        db_session,
        ADMIN,
    )
    product = await db_session.get(Product, small)
    assert product is not None
    product.is_active = False
    db_session.add(product)
    await db_session.commit()

    page = await _page(db_session)
    assert [h.product.id for h in page.highlights] == [medium]
    admin = await brand_pages.admin_get_highlights(brand_id, db_session, ADMIN)
    assert [(h.product_id, h.visible) for h in admin] == [
        (small, False),
        (medium, True),
    ]


async def test_the_selection_is_replaced_whole_and_checked(
    db_session: AsyncSession,
) -> None:
    brand_id, (small, medium, rack) = await _seed(db_session)
    await brand_pages.admin_replace_highlights(
        brand_id,
        BrandHighlightsWrite(
            items=[BrandHighlightWrite(product_id=p) for p in (small, medium, rack)]
        ),
        db_session,
        ADMIN,
    )
    # Reordered and shortened in one call.
    again = await brand_pages.admin_replace_highlights(
        brand_id,
        BrandHighlightsWrite(
            items=[BrandHighlightWrite(product_id=p) for p in (rack, small)]
        ),
        db_session,
        ADMIN,
    )
    assert [h.product_id for h in again] == [rack, small]

    with pytest.raises(AppError) as twice:
        await brand_pages.admin_replace_highlights(
            brand_id,
            BrandHighlightsWrite(
                items=[BrandHighlightWrite(product_id=small)] * 2,
            ),
            db_session,
            ADMIN,
        )
    assert twice.value.code == "brand.highlight_duplicate"
    with pytest.raises(AppError) as unknown:
        await brand_pages.admin_replace_highlights(
            brand_id,
            BrandHighlightsWrite(items=[BrandHighlightWrite(product_id=uuid.uuid4())]),
            db_session,
            ADMIN,
        )
    assert unknown.value.code == "brand.highlight_product_not_found"
    # Nothing changed by the refused calls.
    kept = await brand_pages.admin_get_highlights(brand_id, db_session, ADMIN)
    assert [h.product_id for h in kept] == [rack, small]


async def test_a_product_added_must_be_on_sale_and_the_search_offers_only_those(
    db_session: AsyncSession,
) -> None:
    """Owner's decision: another brand's product may join the selection, but
    only a product on sale; one already chosen that left the catalogue stays
    (skipped by the page, flagged in the admin)."""
    brand_id, (small, medium, rack) = await _seed(db_session)
    other = Brand(name="APC", slug="apc")
    db_session.add(other)
    await db_session.flush()
    ups = _nas("TS-UPS onduleur", other.id, "30000")
    ups.manufacturer = "APC"
    archived = _nas("TS-ancien", brand_id, "10000")
    archived.is_admin_active = False
    db_session.add_all([ups, archived])
    ups_id, archived_id = ups.id, archived.id
    await db_session.commit()

    found = await brand_pages.admin_highlight_candidates(
        brand_id, db_session, ADMIN, search="TS-"
    )
    ids = [c.product_id for c in found]
    assert archived_id not in ids
    # The page's brand first, the other brand tagged.
    assert set(ids[:3]) == {small, medium, rack} and ids[3:] == [ups_id]
    assert not any(c.other_brand for c in found[:3])
    assert (found[3].other_brand, found[3].brand_name) == (True, "APC")

    with pytest.raises(AppError) as refused:
        await brand_pages.admin_replace_highlights(
            brand_id,
            BrandHighlightsWrite(
                items=[
                    BrandHighlightWrite(product_id=small),
                    BrandHighlightWrite(product_id=archived_id),
                ]
            ),
            db_session,
            ADMIN,
        )
    assert refused.value.code == "brand.highlight_product_unavailable"
    assert refused.value.details["product_id"] == str(archived_id)

    saved = await brand_pages.admin_replace_highlights(
        brand_id,
        BrandHighlightsWrite(
            items=[
                BrandHighlightWrite(product_id=small),
                BrandHighlightWrite(product_id=ups_id),
            ]
        ),
        db_session,
        ADMIN,
    )
    assert [(h.product_id, h.other_brand, h.brand_name) for h in saved] == [
        (small, False, "QNAP"),
        (ups_id, True, "APC"),
    ]
    # Already in the selection, then deactivated: saving again keeps it.
    product = await db_session.get(Product, small)
    assert product is not None
    product.is_active = False
    db_session.add(product)
    await db_session.commit()
    kept = await brand_pages.admin_replace_highlights(
        brand_id,
        BrandHighlightsWrite(
            items=[
                BrandHighlightWrite(product_id=ups_id),
                BrandHighlightWrite(product_id=small),
            ]
        ),
        db_session,
        ADMIN,
    )
    assert [(h.product_id, h.visible) for h in kept] == [
        (ups_id, True),
        (small, False),
    ]


async def test_offered_means_shown_and_an_unlinked_product_of_the_brand_is_its_own(
    db_session: AsyncSession,
) -> None:
    """The search and the save use the page's test: a product active but not
    publishable (a draft) is neither offered nor accepted. A product not
    linked to a sheet yet whose manufacturer is the brand is not « another
    brand »."""
    brand_id, (small, medium, rack) = await _seed(db_session)
    draft = _nas("TS-brouillon", brand_id, "40000")
    draft.is_draft = True
    unlinked = _nas("TS-433", brand_id, "60000")
    unlinked.brand_id = None
    unlinked.manufacturer = "Qnap"
    db_session.add_all([draft, unlinked])
    draft_id, unlinked_id = draft.id, unlinked.id
    await db_session.commit()

    found = await brand_pages.admin_highlight_candidates(
        brand_id, db_session, ADMIN, search="TS-"
    )
    assert draft_id not in [c.product_id for c in found]
    by_id = {c.product_id: c for c in found}
    assert set(by_id) == {small, medium, rack, unlinked_id}
    assert (by_id[unlinked_id].other_brand, by_id[unlinked_id].brand_name) == (
        False,
        "Qnap",
    )

    with pytest.raises(AppError) as refused:
        await brand_pages.admin_replace_highlights(
            brand_id,
            BrandHighlightsWrite(items=[BrandHighlightWrite(product_id=draft_id)]),
            db_session,
            ADMIN,
        )
    assert refused.value.code == "brand.highlight_product_unavailable"


async def test_a_merge_keeps_the_selection_and_the_packs(
    db_session: AsyncSession,
) -> None:
    """Merging a sheet deleted its « Notre sélection » (ON DELETE CASCADE)
    and detached its packs (ON DELETE SET NULL)."""
    from sqlmodel import col, select

    from app.features.product.models.brand import BrandHighlight
    from app.features.product.models.pack import Pack

    target_id, (small, medium, rack) = await _seed(db_session)
    source = Brand(
        name="QNAP Systems",
        slug="qnap-systems",
        long_description="<p>Texte de la doublure.</p>",
    )
    db_session.add(source)
    await db_session.flush()
    source_id = source.id
    pack = Pack(
        name="NAS PME", slug=f"nas-pme-{uuid.uuid4().hex[:6]}", brand_id=source_id
    )
    db_session.add(pack)
    pack_id = pack.id
    await db_session.commit()
    await brand_pages.admin_replace_highlights(
        target_id,
        BrandHighlightsWrite(
            items=[BrandHighlightWrite(product_id=medium, label="Cible")]
        ),
        db_session,
        ADMIN,
    )
    await brand_pages.admin_replace_highlights(
        source_id,
        BrandHighlightsWrite(
            items=[
                BrandHighlightWrite(product_id=rack, label="Baie", pitch="Huit baies."),
                BrandHighlightWrite(product_id=medium, label="Doublon"),
                BrandHighlightWrite(product_id=small),
            ]
        ),
        db_session,
        ADMIN,
    )

    await brand_pages.admin_merge_brand(
        source_id,
        brand_pages.BrandMerge(target_id=target_id),
        _Request(),  # type: ignore[arg-type]
        db_session,
        ADMIN,
    )

    rows = (
        await db_session.exec(
            select(BrandHighlight)
            .where(col(BrandHighlight.brand_id) == target_id)
            .order_by(col(BrandHighlight.position))
        )
    ).all()
    # The target's own line first and kept; the source's after it, in order.
    assert [(r.product_id, r.label) for r in rows] == [
        (medium, "Cible"),
        (rack, "Baie"),
        (small, None),
    ]
    assert rows[1].pitch == "Huit baies."
    assert len({r.position for r in rows}) == 3
    moved = await db_session.get(Pack, pack_id)
    assert moved is not None
    await db_session.refresh(moved)
    assert moved.brand_id == target_id
    target = await db_session.get(Brand, target_id)
    assert target is not None
    await db_session.refresh(target)
    # The target had no long text: the source's fills it.
    assert target.long_description == "<p>Texte de la doublure.</p>"
