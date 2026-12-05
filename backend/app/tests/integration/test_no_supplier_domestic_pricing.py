"""Integration (real DB): a product with no supplier is priced domestic.

Owner's decision (12/2026): an article with no supplier is the shop's own
goods, already on its customs territory — cost + margin + tax, no import
freight nor customs — unless the admin says otherwise. A product given an
origin place by hand keeps the origin rule (the place decides), and a cost in
a foreign currency (a price paid abroad, before freight and customs) keeps
the import formula.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

import pytest
from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.admin_product import (
    admin_create_product,
    admin_update_product,
)
from app.core.config import settings
from app.features.integrations.models.supplier import Supplier, SupplierKind
from app.features.place.models import Place
from app.features.product.models.product import (
    PricingMode,
    Product,
    ProductCreate,
    ProductUpdate,
)
from app.features.product.services.pricing import calculate_sale_price
from app.features.user.models.user import User

pytestmark = pytest.mark.asyncio


async def _admin(session: AsyncSession) -> User:
    user = User(
        email=f"admin+{uuid.uuid4().hex[:6]}@test.local",
        is_active=True,
        is_superuser=True,
        hashed_password="x",
    )
    session.add(user)
    user_id = user.id
    await session.commit()
    return cast(User, SimpleNamespace(id=user_id, is_superuser=True))


async def _seed_supplier(session: AsyncSession) -> SimpleNamespace:
    """A foreign supplier (import regime) with its own warehouse."""
    main = Place(
        name="Entrepôt principal",
        type="warehouse",
        is_warehouse=True,
        is_main_warehouse=True,
        country="PF",
    )
    abroad = Place(name="Entrepôt France", type="warehouse", country="FR")
    session.add_all([main, abroad])
    await session.flush()
    session.add(
        Supplier(
            code="france",
            name="France",
            kind=SupplierKind.FILE,
            origin_place_id=abroad.id,
            is_domestic=False,
        )
    )
    ids = SimpleNamespace(main=main.id, abroad=abroad.id)
    await session.commit()
    return ids


def _priced(**fields: object) -> ProductCreate:
    return ProductCreate.model_validate(
        {
            "name": f"Article {uuid.uuid4().hex[:6]}",
            "cost_amount": Decimal("1000"),
            "cost_currency": settings.REFERENCE_CURRENCY,
            "customs_rate_pct": Decimal("20"),
            "margin_rate_pct": Decimal("0"),
            **fields,
        }
    )


async def test_creation_without_supplier_prices_domestic(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    created = await admin_create_product(
        session=db_session, current_user=admin, payload=_priced()
    )
    assert created.pricing_mode == PricingMode.DOMESTIC

    product = await db_session.get(Product, created.id)
    assert product is not None
    domestic_price = await calculate_sale_price(db_session, product)
    # The same article priced as an import pays the 20 % customs on top.
    product.pricing_mode = PricingMode.IMPORT
    import_price = await calculate_sale_price(db_session, product)
    assert domestic_price < import_price
    product.pricing_mode = PricingMode.DOMESTIC
    product.customs_rate_pct = Decimal("90")
    # No customs at all in the domestic formula, whatever the rate.
    assert await calculate_sale_price(db_session, product) == domestic_price


async def test_explicit_mode_wins_at_creation(db_session: AsyncSession) -> None:
    admin = await _admin(db_session)
    created = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=_priced(pricing_mode=PricingMode.IMPORT),
    )
    assert created.pricing_mode == PricingMode.IMPORT

    fixed = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=_priced(pricing_mode=PricingMode.FIXED, base_price=Decimal("5000")),
    )
    assert fixed.pricing_mode == PricingMode.FIXED


async def test_supplier_still_decides_at_creation(db_session: AsyncSession) -> None:
    await _seed_supplier(db_session)
    admin = await _admin(db_session)
    created = await admin_create_product(
        session=db_session, current_user=admin, payload=_priced(supplier_name="france")
    )
    assert created.pricing_mode == PricingMode.IMPORT


async def test_hand_set_origin_place_keeps_the_origin_rule(
    db_session: AsyncSession,
) -> None:
    ids = await _seed_supplier(db_session)
    admin = await _admin(db_session)
    created = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=_priced(supplier_place_id=ids.abroad),
    )
    # No supplier, but the admin said the goods come from abroad.
    assert created.pricing_mode == PricingMode.IMPORT


def _foreign_currency() -> str:
    return "EUR" if settings.REFERENCE_CURRENCY.upper() != "EUR" else "USD"


async def test_cost_in_a_foreign_currency_keeps_import_at_creation(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    created = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=_priced(cost_currency=_foreign_currency()),
    )
    # A price paid abroad has not yet borne the freight and the customs.
    assert created.pricing_mode == PricingMode.IMPORT


async def test_service_stays_fixed(db_session: AsyncSession) -> None:
    admin = await _admin(db_session)
    created = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=_priced(is_service=True, base_price=Decimal("8000")),
    )
    product = await db_session.get(Product, created.id)
    assert product is not None
    assert product.pricing_mode != PricingMode.DOMESTIC
    assert await calculate_sale_price(db_session, product) == Decimal("8000")


async def test_removing_the_supplier_switches_import_to_domestic(
    db_session: AsyncSession,
) -> None:
    ids = await _seed_supplier(db_session)
    admin = await _admin(db_session)
    created = await admin_create_product(
        session=db_session, current_user=admin, payload=_priced(supplier_name="france")
    )
    assert created.pricing_mode == PricingMode.IMPORT
    assert created.supplier_place_id == ids.abroad

    updated = await admin_update_product(
        session=db_session,
        current_user=admin,
        product_id=created.id,
        payload=ProductUpdate(supplier_name=None),
    )
    # The supplier's warehouse it inherited is not a place set by hand.
    assert updated.supplier_name is None
    assert updated.pricing_mode == PricingMode.DOMESTIC


async def test_removing_the_supplier_keeps_an_explicit_or_fixed_mode(
    db_session: AsyncSession,
) -> None:
    await _seed_supplier(db_session)
    admin = await _admin(db_session)
    explicit = await admin_create_product(
        session=db_session, current_user=admin, payload=_priced(supplier_name="france")
    )
    updated = await admin_update_product(
        session=db_session,
        current_user=admin,
        product_id=explicit.id,
        payload=ProductUpdate(supplier_name=None, pricing_mode=PricingMode.IMPORT),
    )
    assert updated.pricing_mode == PricingMode.IMPORT

    fixed = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=_priced(
            supplier_name="france",
            pricing_mode=PricingMode.FIXED,
            base_price=Decimal("5000"),
        ),
    )
    updated = await admin_update_product(
        session=db_session,
        current_user=admin,
        product_id=fixed.id,
        payload=ProductUpdate(supplier_name=None),
    )
    assert updated.pricing_mode == PricingMode.FIXED


async def test_removing_the_supplier_keeps_a_hand_set_place(
    db_session: AsyncSession,
) -> None:
    ids = await _seed_supplier(db_session)
    admin = await _admin(db_session)
    other = Place(name="Entrepôt Chine", type="warehouse", country="CN")
    db_session.add(other)
    other_id = other.id
    await db_session.commit()
    created = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=_priced(supplier_name="france", supplier_place_id=other_id),
    )
    updated = await admin_update_product(
        session=db_session,
        current_user=admin,
        product_id=created.id,
        payload=ProductUpdate(supplier_name=None),
    )
    assert updated.supplier_place_id != ids.abroad
    assert updated.pricing_mode == PricingMode.IMPORT


async def test_removing_the_supplier_keeps_import_for_a_foreign_cost(
    db_session: AsyncSession,
) -> None:
    await _seed_supplier(db_session)
    admin = await _admin(db_session)
    created = await admin_create_product(
        session=db_session,
        current_user=admin,
        payload=_priced(supplier_name="france", cost_currency=_foreign_currency()),
    )
    updated = await admin_update_product(
        session=db_session,
        current_user=admin,
        product_id=created.id,
        payload=ProductUpdate(supplier_name=None),
    )
    assert updated.pricing_mode == PricingMode.IMPORT


async def test_supplier_managed_products_are_untouched(
    db_session: AsyncSession,
) -> None:
    admin = await _admin(db_session)
    synced = Product(
        name="Synchronisé",
        is_supplier_managed=True,
        supplier_name="ingram_micro",
        supplier_sku="SKU-1",
        pricing_mode=PricingMode.IMPORT,
    )
    db_session.add(synced)
    synced_id = synced.id
    await db_session.commit()
    updated = await admin_update_product(
        session=db_session,
        current_user=admin,
        product_id=synced_id,
        payload=ProductUpdate(name="Renommé"),
    )
    assert updated.pricing_mode == PricingMode.IMPORT


# The rows the data migration d4a8c2e6f1b9 converts (same condition).
MIGRATION_CONDITION = """
    supplier_name IS NULL
    AND supplier_place_id IS NULL
    AND pricing_mode = 'import'
    AND is_service IS NOT TRUE
    AND is_supplier_managed IS NOT TRUE
    AND (cost_currency IS NULL OR upper(cost_currency) = :reference)
"""


async def test_migration_condition_selects_only_supplierless_imports(
    db_session: AsyncSession,
) -> None:
    ids = await _seed_supplier(db_session)
    rows = {
        "own": Product(
            name="own",
            pricing_mode=PricingMode.IMPORT,
            cost_currency=settings.REFERENCE_CURRENCY,
        ),
        "foreign": Product(
            name="foreign",
            pricing_mode=PricingMode.IMPORT,
            cost_currency=_foreign_currency(),
        ),
        "placed": Product(
            name="placed", pricing_mode=PricingMode.IMPORT, supplier_place_id=ids.abroad
        ),
        "supplier": Product(
            name="supplier", pricing_mode=PricingMode.IMPORT, supplier_name="france"
        ),
        "managed": Product(
            name="managed",
            pricing_mode=PricingMode.IMPORT,
            is_supplier_managed=True,
        ),
        "service": Product(
            name="service", pricing_mode=PricingMode.IMPORT, is_service=True
        ),
        "fixed": Product(name="fixed", pricing_mode=PricingMode.FIXED),
    }
    db_session.add_all(rows.values())
    await db_session.commit()
    picked = (
        await db_session.exec(  # type: ignore[call-overload]
            text(f"SELECT name FROM products WHERE {MIGRATION_CONDITION}"),
            params={"reference": settings.REFERENCE_CURRENCY.upper()},
        )
    ).all()
    assert {name for (name,) in picked} == {"own"}
