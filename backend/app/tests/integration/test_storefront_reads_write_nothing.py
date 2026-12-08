"""Integration: the storefront search and the brand page never write.

Real Postgres. Showing a product set its display price on the loaded row as a
*change*: autoflush then sent ``UPDATE products`` for every row of the page
and held the row locks until the request ended, so a visitor queued behind
any writer of one of those rows (price refresh, supplier sync, checkout) and
the others behind him. A row without a cached price was even written through
a second connection on every view. The reads now set display values as
committed state, run with autoflush off, and leave persisting to the pricing
task. The application's connections also run with JIT off.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

import pytest
from fastapi import Response
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import admin_product, brand_pages, product_catalog
from app.core.db import make_engine
from app.features.product.models.brand import Brand
from app.features.product.models.product import (
    PricingMode,
    Product,
    ProductSearchRequest,
    ProductUpdate,
)
from app.features.user.models.user import User
from app.tasks.pricing_tasks import refresh_sale_prices
from app.tests.integration.conftest import TEST_DATABASE_URL

pytestmark = pytest.mark.asyncio

_WRITES = ("INSERT", "UPDATE", "DELETE")


class _Request:
    class url:  # noqa: N801 - mimics starlette's request.url
        scheme = "http"
        netloc = "test"


def _engine(session: AsyncSession) -> AsyncEngine:
    bind = session.bind
    assert isinstance(bind, AsyncEngine)
    return bind


@contextmanager
def _statements(engine: AsyncEngine) -> Iterator[list[str]]:
    """Every statement sent to the database while the block runs."""
    seen: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        seen.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


@contextmanager
def _checkouts(engine: AsyncEngine) -> Iterator[list[int]]:
    """Connections taken from the pool while the block runs."""
    taken: list[int] = []

    def checkout(*_args: Any) -> None:
        taken.append(1)

    event.listen(engine.sync_engine, "checkout", checkout)
    try:
        yield taken
    finally:
        event.remove(engine.sync_engine, "checkout", checkout)


def _writes(statements: list[str]) -> list[str]:
    return [s for s in statements if s.lstrip().split(None, 1)[0].upper() in _WRITES]


def _product(name: str, brand_id: uuid.UUID, **values: Any) -> Product:
    return Product(
        name=name,
        description="NAS de test",
        brand_id=brand_id,
        manufacturer="QNAP",
        supplier_name="tahiti",
        supplier_sku=f"sku-{uuid.uuid4().hex[:8]}",
        supplier_quantity=Decimal("5"),
        is_enriched=True,
        **values,
    )


async def _seed(session: AsyncSession) -> dict[str, uuid.UUID]:
    """A shown brand: a computed price (sale price ≠ ``base_price``), a typed
    one, and one in the selection."""
    brand = Brand(name="QNAP", slug="qnap", is_validated=True, is_active=True)
    session.add(brand)
    await session.flush()
    computed = _product(
        "TS-264",
        brand.id,
        pricing_mode=PricingMode.DOMESTIC,
        base_price=Decimal("40000"),
        cost_amount=Decimal("40000"),
    )
    fixed = _product(
        "TS-464", brand.id, pricing_mode=PricingMode.FIXED, base_price=Decimal("98000")
    )
    session.add_all([computed, fixed])
    ids = {"brand": brand.id, "computed": computed.id, "fixed": fixed.id}
    await session.commit()
    await refresh_sale_prices(session)
    await brand_pages.admin_replace_highlights(
        ids["brand"],
        brand_pages.BrandHighlightsWrite(
            items=[brand_pages.BrandHighlightWrite(product_id=ids["computed"])]
        ),
        session,
        None,  # type: ignore[arg-type]  # the superuser is only a guard
    )
    session.expunge_all()
    return ids


async def _stored(session: AsyncSession, product_id: uuid.UUID) -> dict[str, Any]:
    """The row as stored, read on a connection of its own."""
    async with _engine(session).connect() as connection:
        row = (
            await connection.execute(
                text(
                    "SELECT base_price, sale_price_cached FROM products WHERE id = :id"
                ),
                {"id": product_id},
            )
        ).one()
    return {"base_price": row[0], "sale_price_cached": row[1]}


async def _search(session: AsyncSession, **values: Any) -> Any:
    return await product_catalog.search_products(
        session, ProductSearchRequest(**values), None
    )


async def _brand_page(session: AsyncSession) -> brand_pages.BrandPageFull:
    return await brand_pages.get_brand_page(
        "qnap",
        _Request(),  # type: ignore[arg-type]
        Response(),
        session,
        None,
    )


async def test_the_brand_search_writes_nothing_and_shows_the_sale_price(
    db_session: AsyncSession,
) -> None:
    ids = await _seed(db_session)
    before = await _stored(db_session, ids["computed"])
    assert before["sale_price_cached"] != before["base_price"]

    with _statements(_engine(db_session)) as statements:
        found = await _search(db_session, brand_id=ids["brand"], sort="newest")

    assert _writes(statements) == []
    assert not db_session.dirty
    shown = {p.id: p for p in found.data}
    assert Decimal(str(shown[ids["computed"]].base_price)) == Decimal(
        str(before["sale_price_cached"])
    )
    assert await _stored(db_session, ids["computed"]) == before


async def test_the_brand_page_writes_nothing_and_shows_the_sale_price(
    db_session: AsyncSession,
) -> None:
    ids = await _seed(db_session)
    before = await _stored(db_session, ids["computed"])

    with _statements(_engine(db_session)) as statements:
        page = await _brand_page(db_session)

    assert _writes(statements) == []
    assert not db_session.dirty
    assert page.product_count == 2
    [highlight] = page.highlights
    assert Decimal(str(highlight.product.base_price)) == Decimal(
        str(before["sale_price_cached"])
    )
    assert await _stored(db_session, ids["computed"]) == before


async def test_the_search_does_not_wait_for_a_writer_holding_a_shown_row(
    db_session: AsyncSession,
) -> None:
    """A supplier sync or a checkout holding one product of the page: the
    visitor's read goes through (an UPDATE of that row used to wait for it)."""
    ids = await _seed(db_session)
    async with _engine(db_session).connect() as writer:
        await writer.execute(
            text("SELECT id FROM products WHERE id = :id FOR UPDATE"),
            {"id": ids["computed"]},
        )
        found = await asyncio.wait_for(
            _search(db_session, brand_id=ids["brand"], sort="newest"), timeout=15
        )
        page = await asyncio.wait_for(_brand_page(db_session), timeout=15)
        await writer.rollback()
    assert {p.id for p in found.data} == {ids["computed"], ids["fixed"]}
    assert [h.product.id for h in page.highlights] == [ids["computed"]]


async def test_a_row_without_a_cached_price_is_shown_priced_and_left_alone(
    db_session: AsyncSession,
) -> None:
    ids = await _seed(db_session)
    async with _engine(db_session).begin() as connection:
        await connection.execute(
            text("UPDATE products SET sale_price_cached = NULL WHERE id = :id"),
            {"id": ids["fixed"]},
        )
    # The session holds no connection: the search takes the request's one.
    await db_session.rollback()

    with (
        _statements(_engine(db_session)) as statements,
        _checkouts(_engine(db_session)) as checkouts,
    ):
        found = await _search(db_session, brand_id=ids["brand"], sort="newest")

    assert _writes(statements) == []
    # The request's own connection only: no second one to write the price.
    assert len(checkouts) == 1
    shown = {p.id: p for p in found.data}
    assert Decimal(str(shown[ids["fixed"]].base_price)) == Decimal("98000")
    assert (await _stored(db_session, ids["fixed"]))["sale_price_cached"] is None


async def _admin(session: AsyncSession) -> User:
    admin = User(
        email="admin@test.local", is_active=True, is_superuser=True, hashed_password="x"
    )
    session.add(admin)
    await session.commit()
    await session.refresh(admin)  # expired by the commit
    return admin


async def test_an_admin_reference_equal_to_the_shown_price_is_stored(
    db_session: AsyncSession,
) -> None:
    """The admin edit loads the product runtime-priced: typing the shown
    price as the new reference must still store it (it was compared with the
    shown price, seen unchanged and left out of the UPDATE)."""
    ids = await _seed(db_session)
    admin = await _admin(db_session)
    before = await _stored(db_session, ids["computed"])
    shown = Decimal(str(before["sale_price_cached"]))
    assert shown != Decimal(str(before["base_price"]))

    await admin_product.admin_update_product(
        session=db_session,
        current_user=admin,
        product_id=ids["computed"],
        payload=ProductUpdate(base_price=shown, name="TS-264 bis"),
    )

    assert Decimal(str((await _stored(db_session, ids["computed"]))["base_price"])) == (
        shown
    )


async def test_application_connections_run_without_jit(
    db_session: AsyncSession,
) -> None:
    # The application's engine factory (the one app.core.db.engine is built
    # with), on the test database.
    engine = make_engine(TEST_DATABASE_URL)
    try:
        async with engine.connect() as connection:
            assert (await connection.execute(text("SHOW jit"))).scalar() == "off"
    finally:
        await engine.dispose()
    # The integration tests run with the same settings.
    assert (await db_session.exec(text("SHOW jit"))).scalar() == "off"  # type: ignore[call-overload]


async def test_a_search_without_facets_runs_fewer_statements(
    db_session: AsyncSession,
) -> None:
    ids = await _seed(db_session)

    with _statements(_engine(db_session)) as with_facets:
        default = await _search(db_session, brand_id=ids["brand"], sort="newest")
    db_session.expunge_all()
    with _statements(_engine(db_session)) as without_facets:
        bare = await _search(
            db_session, brand_id=ids["brand"], sort="newest", with_facets=False
        )

    assert default.facets.manufacturers == {"QNAP": 2}
    assert bare.facets.manufacturers == {}
    assert bare.facets.categories == {}
    assert [p.id for p in bare.data] == [p.id for p in default.data]
    assert bare.count == default.count == 2
    assert len(without_facets) <= len(with_facets) - 4
