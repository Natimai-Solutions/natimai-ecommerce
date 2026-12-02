"""Integration tests (real DB): configurations (lot D1 of the brand and quote
chantier) — the « à partir de » price of the required components, options
apart, a hidden or quote-only component, the lists of a brand and of a
product, the admin's checks, and a quote request naming the configuration."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Request, Response
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes import packs as pack_routes
from app.api.routes import quote_direct
from app.api.routes.quote_direct import (
    DirectQuoteItem,
    DirectQuoteRequestSubmit,
    create_direct_quote_request,
)
from app.core.config import settings
from app.core.errors import AppError
from app.features.cart.models.quote_request import QuoteContext, QuoteRequest
from app.features.product.models.brand import Brand
from app.features.product.models.product import (
    AvailabilityMode,
    PricingMode,
    Product,
    QuotePriceHint,
    SaleMode,
)
from app.features.product.services.pack_update import PackItemWrite, PackWrite
from app.features.user.models.user import User
from app.tasks.pricing_tasks import refresh_sale_prices

pytestmark = pytest.mark.asyncio


class _Request:
    headers: dict[str, str] = {}
    client = SimpleNamespace(host="10.0.0.4")

    class url:  # noqa: N801 - mimics starlette's request.url
        scheme = "http"
        netloc = "test"


ADMIN: Any = None


def _product(name: str, price: str, **fields: Any) -> Product:
    values: dict[str, Any] = {
        "description": "article de test",
        "pricing_mode": PricingMode.FIXED,
        "base_price": Decimal(price),
        "supplier_name": "tahiti",
        "supplier_sku": f"sku-{uuid.uuid4().hex[:8]}",
        "supplier_quantity": Decimal("5"),
        "is_enriched": True,
    }
    return Product(name=name, **{**values, **fields})


async def _seed(session: AsyncSession) -> SimpleNamespace:
    brand = Brand(name="QNAP", slug="qnap")
    session.add(brand)
    await session.flush()
    nas = _product("NAS 4 baies", "98000", brand_id=brand.id)
    disk = _product("Disque 8 To", "32000")
    ups = _product("Onduleur 1500 VA", "45000", supplier_quantity=Decimal("0"))
    session.add_all([nas, disk, ups])
    seed = SimpleNamespace(brand_id=brand.id, nas=nas.id, disk=disk.id, ups=ups.id)
    await session.commit()
    await refresh_sale_prices(session)
    return seed


async def _create(session: AsyncSession, seed: SimpleNamespace, **fields: Any) -> Any:
    body: dict[str, Any] = {
        "name": "NAS PME prêt à l'emploi",
        "summary": "NAS 4 baies, deux disques en miroir, onduleur.",
        "brand_id": seed.brand_id,
        "is_published": True,
        "items": [
            PackItemWrite(product_id=seed.nas, quantity=1),
            PackItemWrite(product_id=seed.disk, quantity=2, note="Miroir RAID 1"),
            PackItemWrite(product_id=seed.ups, quantity=1, is_optional=True),
        ],
    }
    return await pack_routes.admin_create_pack(
        PackWrite(**{**body, **fields}),
        _Request(),  # type: ignore[arg-type]
        session,
        ADMIN,
    )


async def _page(session: AsyncSession, slug: str) -> pack_routes.PackPagePublic:
    return await pack_routes.get_pack_page(
        slug,
        _Request(),  # type: ignore[arg-type]
        Response(),
        session,
        None,
    )


async def test_the_price_sums_the_required_components(db_session: AsyncSession) -> None:
    seed = await _seed(db_session)
    created = await _create(db_session, seed)
    assert created.slug == "nas-pme-pret-a-l-emploi"

    page = await _page(db_session, created.slug)
    # 98 000 + 2 × 32 000; the optional UPS (out of stock) stays outside.
    assert page.price_from == Decimal("162000")
    assert page.available is True and page.complete is True
    assert page.on_quote is False
    assert [
        (line.product.id, line.quantity, line.is_optional) for line in page.lines
    ] == [
        (seed.nas, 1, False),
        (seed.disk, 2, False),
        (seed.ups, 1, True),
    ]
    assert page.lines[1].note == "Miroir RAID 1"
    assert page.brand_name == "QNAP"

    by_brand = await pack_routes.list_packs(
        _Request(),  # type: ignore[arg-type]
        Response(),
        db_session,
        None,
        brand_id=seed.brand_id,
    )
    by_product = await pack_routes.list_packs(
        _Request(),  # type: ignore[arg-type]
        Response(),
        db_session,
        None,
        product_id=seed.disk,
    )
    assert [p.slug for p in by_brand] == [p.slug for p in by_product] == [created.slug]


async def test_a_missing_or_quote_only_component_changes_the_whole(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    created = await _create(db_session, seed)

    nas = await db_session.get(Product, seed.nas)
    assert nas is not None
    nas.sale_mode = SaleMode.QUOTE
    nas.quote_price_hint = QuotePriceHint.NONE
    db_session.add(nas)
    await db_session.commit()
    page = await _page(db_session, created.slug)
    # On quote, and its price hidden: the configuration's price too.
    assert page.on_quote is True and page.price_from is None

    disk = await db_session.get(Product, seed.disk)
    assert disk is not None
    disk.is_active = False
    db_session.add(disk)
    await db_session.commit()
    page = await _page(db_session, created.slug)
    assert page.complete is False and page.available is False
    assert seed.disk not in {line.product.id for line in page.lines}
    admin = await pack_routes.admin_list_packs(
        _Request(),  # type: ignore[arg-type]
        db_session,
        ADMIN,
    )
    assert admin[0].hidden_count == 1


async def test_a_required_component_out_of_stock_makes_it_unavailable(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    created = await _create(
        db_session,
        seed,
        items=[
            PackItemWrite(product_id=seed.nas, quantity=1),
            PackItemWrite(product_id=seed.ups, quantity=1),
        ],
    )
    page = await _page(db_session, created.slug)
    assert page.price_from == Decimal("143000") and page.available is False

    ups = await db_session.get(Product, seed.ups)
    assert ups is not None
    ups.availability_mode = AvailabilityMode.CONTINUOUS
    db_session.add(ups)
    await db_session.commit()
    assert (await _page(db_session, created.slug)).available is True


async def test_the_admin_checks_and_unpublished_pages_hide(
    db_session: AsyncSession,
) -> None:
    seed = await _seed(db_session)
    with pytest.raises(AppError) as twice:
        await _create(
            db_session,
            seed,
            items=[
                PackItemWrite(product_id=seed.nas),
                PackItemWrite(product_id=seed.nas),
            ],
        )
    assert twice.value.code == "pack.item_duplicate"
    with pytest.raises(AppError) as empty:
        await _create(
            db_session,
            seed,
            items=[PackItemWrite(product_id=seed.ups, is_optional=True)],
        )
    assert empty.value.code == "pack.empty"

    draft = await _create(db_session, seed, is_published=False)
    with pytest.raises(AppError) as hidden:
        await _page(db_session, draft.slug)
    assert hidden.value.code == "pack.not_found"
    with pytest.raises(AppError) as taken:
        await _create(db_session, seed)
    assert taken.value.code == "pack.slug_taken"


async def test_a_quote_request_names_the_configuration(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "EMAIL_SUPPORT", "support@example.pf")
    mailed: list[dict[str, Any]] = []

    async def _deliver(**kwargs: Any) -> bool:
        mailed.append(kwargs)
        return True

    monkeypatch.setattr(quote_direct, "_send_quote_support_email", _deliver)
    seed = await _seed(db_session)
    created = await _create(db_session, seed)
    buyer = User(
        email=f"buyer+{uuid.uuid4().hex[:8]}@test.local",
        is_active=True,
        hashed_password="x",
    )
    db_session.add(buyer)
    await db_session.flush()
    buyer_id, buyer_email = buyer.id, buyer.email
    await db_session.commit()
    customer = cast(
        User,
        SimpleNamespace(
            id=buyer_id,
            email=buyer_email,
            full_name=None,
            phone=None,
            price_group_id=None,
            is_superuser=False,
        ),
    )
    response = await create_direct_quote_request(
        DirectQuoteRequestSubmit(
            context_type=QuoteContext.PACK,
            context_id=created.id,
            items=[
                DirectQuoteItem(product_id=seed.nas, quantity=1),
                DirectQuoteItem(product_id=seed.disk, quantity=2),
            ],
            notes="Avec installation.",
        ),
        cast(Request, _Request()),
        db_session,
        customer,
    )
    context = (
        await db_session.exec(
            select(QuoteRequest.context_type, QuoteRequest.context_id).where(
                col(QuoteRequest.id) == response.quote_request_id
            )
        )
    ).one()
    assert tuple(context) == ("pack", created.id)
    assert "NAS PME" in mailed[0]["text"]
