"""Integration tests (real DB): the catalogue's manufacturer filter (``?mfr=``)
follows the brand sheet like the « See the brand page » link — the sheet's
name, an alias or a spelling of the same key list the brand's products — and
keeps the free-text match for every other name (lot BR, 02/12/2026)."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import event, literal
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.product_catalog import search_products as search_route
from app.features.product.crud.product import crud_product
from app.features.product.models.brand import Brand
from app.features.product.models.product import (
    PricingMode,
    Product,
    ProductSearchRequest,
)
from app.features.product.services import brands
from app.features.product.services.brand_names import brand_key, brand_key_sql
from app.tasks.pricing_tasks import refresh_sale_prices

pytestmark = pytest.mark.asyncio


def _product(
    name: str, manufacturer: str, brand: Brand | None = None, *, shown: bool = True
) -> Product:
    return Product(
        name=name,
        description="article de test",
        manufacturer=manufacturer,
        brand_id=brand.id if brand is not None else None,
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal("10000"),
        supplier_name="tahiti",
        supplier_sku=f"sku-{uuid.uuid4().hex[:8]}",
        supplier_quantity=Decimal("5"),
        is_enriched=True,
        is_admin_active=shown,
    )


async def _catalogue(session: AsyncSession) -> None:
    hp = Brand(name="HP", slug="hp")
    hpe = Brand(name="HPE", slug="hpe")
    toshiba = Brand(name="Toshiba", slug="toshiba")
    dynabook = Brand(name="Dynabook", slug="dynabook")
    pending = Brand(name="Inconnue Corp", slug="inconnue-corp", is_validated=False)
    hidden = Brand(name="Cachée", slug="cachee", is_active=False)
    session.add_all([hp, hpe, toshiba, dynabook, pending, hidden])
    await session.flush()
    await brands.set_aliases(session, hp, ["Hewlett-Packard"])
    # Dynabook holds the old name « Toshiba » (laptops) as its alias.
    await brands.set_aliases(session, dynabook, ["Toshiba"])
    session.add_all(
        [
            _product("Portable", "HP Inc.", hp),
            _product("Imprimante", "Hewlett-Packard", hp),
            _product("Écran", "HP", hp),
            # Imported, not linked to a sheet yet (the background link).
            _product("Station", "Hewlett-Packard"),
            _product("Clavier", "hp"),
            # Spellings of HP's keys, neither its name nor an alias text:
            # the link will put them under HP, the facet counts them there.
            _product("Traceur", "HP Inc"),
            _product("Scanner", "HEWLETT PACKARD"),
            # Hidden from the shop: never listed, whatever the filter.
            _product("Secret", "HP", hp, shown=False),
            _product("Secret bis", "Hewlett-Packard", shown=False),
            _product("Serveur", "HPE", hpe),
            _product("Tablette", "Toshiba", toshiba),
            _product("Ultrabook", "Toshiba"),
            _product("Ultrabook bis", "Toshiba Corp."),
            _product("Inconnu", "Inconnue Corp", pending),
            _product("Inconnu Europe", "Inconnue Corp Europe", pending),
            _product("Caché", "Cachée", hidden),
            _product("Lenovo", "Lenovo"),
        ]
    )
    await session.commit()
    await refresh_sale_prices(session)


async def _names(session: AsyncSession, manufacturer: str) -> set[str]:
    found: dict[str, Any] = await crud_product.search_products(
        session, manufacturer=manufacturer, group_offers=False, with_facets=False
    )
    return {p.name for p in found["data"]}


HP_PRODUCTS = {
    "Portable",
    "Imprimante",
    "Écran",
    "Station",
    "Clavier",
    "Traceur",
    "Scanner",
}
DYNABOOK_PRODUCTS = {"Ultrabook", "Ultrabook bis"}


async def test_every_spelling_of_a_shown_sheet_lists_its_products(
    db_session: AsyncSession,
) -> None:
    await _catalogue(db_session)
    # The facet's name, another case, an alias, spellings of the same key.
    for spelling in ("HP", " hp ", "Hewlett-Packard", "hewlett packard", "HP Inc."):
        assert await _names(db_session, spelling) == HP_PRODUCTS, spelling
    # « HPE » is another sheet: « HP » no longer finds it by its text.
    assert await _names(db_session, "HPE") == {"Serveur"}


async def test_a_product_not_linked_yet_counts_under_the_sheet_of_its_key(
    db_session: AsyncSession,
) -> None:
    """A product imported under a spelling of the brand that is neither its
    name nor an alias text (« HP Inc », « HEWLETT PACKARD ») counts under the
    sheet in the facet and is listed by every spelling of it: no facet row of
    its own that the filter would read as the whole brand (review of the
    manufacturer filter: the facet said 1, the list 41)."""
    await _catalogue(db_session)
    for spelling in ("HP", "HP Inc", "HP Inc.", "HEWLETT PACKARD"):
        found: dict[str, Any] = await crud_product.search_products(
            db_session, manufacturer=spelling, group_offers=False
        )
        assert {p.name for p in found["data"]} == HP_PRODUCTS, spelling
        assert found["facets"]["manufacturers"] == {"HP": len(HP_PRODUCTS)}
    makers = (await crud_product.search_products(db_session, group_offers=False))[
        "facets"
    ]["manufacturers"]
    assert "HP Inc" not in makers and "HEWLETT PACKARD" not in makers


async def test_a_spelling_whose_alias_sheet_is_not_shown_keeps_its_text(
    db_session: AsyncSession,
) -> None:
    """An alias of a sheet to validate holds the key: the product supplied
    under that spelling shows under its own text, never under the shown
    sheet of the same name key, in the facet as in the filter."""
    await _catalogue(db_session)
    pending = (
        await db_session.exec(select(Brand).where(col(Brand.slug) == "inconnue-corp"))
    ).one()
    await brands.set_aliases(db_session, pending, ["Canon Inc."])
    db_session.add(Brand(name="Canon", slug="canon"))
    db_session.add(_product("Appareil", "Canon Ltd"))
    await db_session.commit()
    await refresh_sale_prices(db_session)
    makers = (await crud_product.search_products(db_session, group_offers=False))[
        "facets"
    ]["manufacturers"]
    assert makers["Canon Ltd"] == 1 and "Canon" not in makers
    assert await _names(db_session, "Canon") == set()
    assert await _names(db_session, "Canon Ltd") == {"Appareil"}


async def test_the_sql_key_is_the_python_key(db_session: AsyncSession) -> None:
    """The facet and the filter compute ``brand_key`` in SQL: word for word
    the key the link and the aliases store."""
    names = [
        "HP Inc.",
        "  Hewlett-Packard  Co. ",
        "Straße GmbH",
        "Café Ltd",
        "ﬁne Corp",
        "Co Inc",
        "SA",
        "Inc",
        "Société Générale S.A.",
        "Ünïcödé — 東芝",
        "!!!",
        "",
        "a" * 120 + " inc",
        "Dell  Technologies, Inc",
    ]
    for name in names:
        sql_key = (await db_session.exec(select(brand_key_sql(literal(name))))).one()
        assert sql_key == brand_key(name), name


async def test_a_spelling_another_sheet_holds_stays_with_it(
    db_session: AsyncSession,
) -> None:
    """« Toshiba » is a sheet and Dynabook's alias: a product supplied as
    « Toshiba » and not linked yet goes where the link will put it (the
    alias holder), in the filter as in the facet."""
    await _catalogue(db_session)
    assert await _names(db_session, "Toshiba") == {"Tablette"}
    assert await _names(db_session, "Dynabook") == DYNABOOK_PRODUCTS


async def test_other_names_keep_the_text_match(db_session: AsyncSession) -> None:
    await _catalogue(db_session)
    # A sheet to validate or hidden: its products under the supplier's text.
    assert await _names(db_session, "Inconnue Corp") == {"Inconnu", "Inconnu Europe"}
    assert await _names(db_session, "Inconnue") == {"Inconnu", "Inconnu Europe"}
    assert await _names(db_session, "Cachée") == {"Caché"}
    # An unknown name: free text, % and _ literal.
    assert await _names(db_session, "Leno") == {"Lenovo"}
    assert await _names(db_session, "Marque inexistante") == set()
    assert await _names(db_session, "%") == set()


async def test_facet_counts_match_the_filtered_results(
    db_session: AsyncSession,
) -> None:
    await _catalogue(db_session)
    everything: dict[str, Any] = await crud_product.search_products(
        db_session, group_offers=False
    )
    makers: dict[str, int] = everything["facets"]["manufacturers"]
    assert makers["HP"] == len(HP_PRODUCTS)
    assert "Hewlett-Packard" not in makers and "hp" not in makers
    assert makers["Toshiba"] == 1 and makers["Dynabook"] == len(DYNABOOK_PRODUCTS)
    # Each facet value the storefront sends back finds what it counted (but
    # a free-text name, matched as a part of the text as before: « Inconnue
    # Corp » also finds « Inconnue Corp Europe »).
    for value, counted in makers.items():
        if value == "Inconnue Corp":
            continue
        found = await crud_product.search_products(
            db_session, manufacturer=value, group_offers=False
        )
        assert found["count"] == counted, value
        # And the filtered page's facet says the same.
        assert sum(found["facets"]["manufacturers"].values()) == counted, value
    # Through an alias, the facet names the sheet.
    by_alias = await crud_product.search_products(
        db_session, manufacturer="Hewlett-Packard", group_offers=False
    )
    assert by_alias["facets"]["manufacturers"] == {"HP": len(HP_PRODUCTS)}


async def test_the_route_filters_and_links_the_same_sheet(
    db_session: AsyncSession,
) -> None:
    await _catalogue(db_session)
    found = await search_route(
        db_session, ProductSearchRequest(manufacturer="HP Inc."), None
    )
    assert {p.name for p in found.data} == HP_PRODUCTS
    assert found.brand_page is not None and found.brand_page.slug == "hp"
    pending = await search_route(
        db_session, ProductSearchRequest(manufacturer="Inconnue Corp"), None
    )
    assert pending.count == 2 and pending.brand_page is None


async def test_the_filter_queries_do_not_grow_with_the_sheets(
    db_session: AsyncSession,
) -> None:
    """Resolving the filter reads the alias key and the shown sheets in a
    fixed number of queries, whatever the number of sheets."""
    await _catalogue(db_session)
    statements: list[str] = []
    assert db_session.bind is not None
    engine = db_session.bind.sync_engine

    def count(*args: Any) -> None:
        statements.append(str(args[2]))

    async def queries(manufacturer: str) -> int:
        db_session.expire_all()
        statements.clear()
        event.listen(engine, "before_cursor_execute", count)
        try:
            await search_route(
                db_session, ProductSearchRequest(manufacturer=manufacturer), None
            )
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return len(statements)

    spellings = ("HP", "Hewlett-Packard", "HP Inc.", "Marque inexistante")
    before = {s: await queries(s) for s in spellings}
    for n in range(30):
        db_session.add(Brand(name=f"Marque {n}", slug=f"marque-{n}"))
        db_session.add(
            Brand(name=f"Fournisseur {n}", slug=f"fournisseur-{n}", is_validated=False)
        )
        db_session.add(_product(f"Article {n}", f"Marque {n}"))
    await db_session.commit()
    await refresh_sale_prices(db_session)
    after = {s: await queries(s) for s in spellings}
    assert after == before
