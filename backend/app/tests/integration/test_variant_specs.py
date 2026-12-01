"""Integration: the characteristics of a picked variant (real Postgres).

The product page shows the parent's characteristics; once a variant is
picked, its own values (typed in the variants panel, ``manual``) replace the
parent's and those only it has are added — the key-spec tiles and the table
alike. A value the variant repeats from its parent changes nothing.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.routes.product_catalog import get_product_variant_specs
from app.core.errors import AppError
from app.features.product.models.product import PricingMode, Product, ProductCreate
from app.features.product.services.key_specs import (
    compute_key_specs,
    compute_variant_spec_overrides,
)
from app.features.product.services.manual_specs import (
    SpecValueWrite,
    apply_manual_specs,
)
from app.features.product.services.spec_projection import upsert_product_specs

_PARENT_SPECS = [
    {
        "group": "Processeur",
        "name": "Famille de processeur",
        "value": "Intel Core Ultra 5",
    },
    {"group": "Mémoire", "name": "Mémoire installée", "value": "16 Go"},
    {"group": "Stockage", "name": "Capacité du SSD", "value": "512 Go"},
    {"group": "Logiciel", "name": "Système d'exploitation", "value": "Windows 11 Pro"},
]


async def _parent(session: AsyncSession) -> Product:
    parent = Product(
        name="ThinkPad E16 Gen 2",
        supplier_name="tahiti",
        supplier_sku=f"tahiti-e16-{uuid.uuid4().hex[:6]}",
        supplier_category="Ordinateur portable",
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal("159900"),
        supplier_quantity=Decimal("4"),
        manufacturer="Lenovo",
        is_enriched=True,
        has_variants=True,
        technical_specifications=_PARENT_SPECS,
    )
    session.add(parent)
    await session.flush()
    await upsert_product_specs(session, parent)
    await session.flush()
    return parent


async def _variant(
    session: AsyncSession, parent: Product, values: dict[str, str]
) -> Product:
    variant = Product(
        name="ThinkPad E16 Gen 2 — 32 Go",
        parent_product_id=parent.id,
        variant_options={"Mémoire": "32 Go"},
        is_supplier_managed=False,
        pricing_mode=PricingMode.FIXED,
        base_price=Decimal("189900"),
        supplier_quantity=Decimal("2"),
        is_enriched=True,
    )
    session.add(variant)
    await session.flush()
    await apply_manual_specs(
        session,
        variant,
        [SpecValueWrite(key=key, value=value) for key, value in values.items()],
    )
    await session.flush()
    return variant


_VARIANT_VALUES = {
    "memory_gb": "32",  # replaces the parent's 16 Go
    "storage_gb": "512",  # same as the parent: changes nothing
    "screen_inches": "16",  # the parent has no screen size
    "gpu_brand": "NVIDIA",  # only the variant, not highlighted
}


@pytest.mark.asyncio
async def test_variant_tiles_are_the_parents_with_its_own_values(
    db_session: AsyncSession,
) -> None:
    parent = await _parent(db_session)
    variant = await _variant(db_session, parent, _VARIANT_VALUES)

    parent_tiles = await compute_key_specs(db_session, parent)
    variant_tiles = await compute_key_specs(db_session, variant)

    assert [(t.key, t.value) for t in parent_tiles] == [
        ("cpu_family", "Intel Core Ultra 5"),
        ("memory_gb", "16 Go"),
        ("storage_gb", "512 Go"),
    ]
    assert [(t.key, t.value) for t in variant_tiles] == [
        ("cpu_family", "Intel Core Ultra 5"),
        ("memory_gb", "32 Go"),
        # Same value as the parent: the parent's (supplier's) wording stays.
        ("storage_gb", "512 Go"),
        ("screen_inches", "16\u00a0pouces"),
    ]


@pytest.mark.asyncio
async def test_variant_overrides_name_the_parent_rows_they_replace(
    db_session: AsyncSession,
) -> None:
    parent = await _parent(db_session)
    variant = await _variant(db_session, parent, _VARIANT_VALUES)

    overrides = await compute_variant_spec_overrides(db_session, parent, variant)

    assert [
        (o.key, o.value, [(r.group, r.name) for r in o.replaces]) for o in overrides
    ] == [
        ("memory_gb", "32 Go", [("Mémoire", "Mémoire installée")]),
        ("screen_inches", "16\u00a0pouces", []),
        ("gpu_brand", "Nvidia", []),
    ]
    assert overrides[2].label == "Marque carte graphique"


@pytest.mark.asyncio
async def test_variant_without_own_values_changes_nothing(
    db_session: AsyncSession,
) -> None:
    parent = await _parent(db_session)
    variant = await _variant(db_session, parent, {"memory_gb": "16"})

    assert await compute_variant_spec_overrides(db_session, parent, variant) == []
    assert [t.value for t in await compute_key_specs(db_session, variant)] == [
        t.value for t in await compute_key_specs(db_session, parent)
    ]


@pytest.mark.asyncio
async def test_variant_specs_endpoint(db_session: AsyncSession) -> None:
    parent = await _parent(db_session)
    variant = await _variant(db_session, parent, _VARIANT_VALUES)

    response = await get_product_variant_specs(
        product_id=parent.id,
        variant_id=variant.id,
        session=db_session,
        current_user=None,
    )

    assert response.variant_id == variant.id
    assert [t.value for t in response.key_specs] == [
        "Intel Core Ultra 5",
        "32 Go",
        "512 Go",
        "16\u00a0pouces",
    ]
    assert [o.key for o in response.specs] == [
        "memory_gb",
        "screen_inches",
        "gpu_brand",
    ]

    # A product that is not one of this parent's variants: not found.
    stranger = await _parent(db_session)
    with pytest.raises(AppError) as exc:
        await get_product_variant_specs(
            product_id=parent.id,
            variant_id=stranger.id,
            session=db_session,
            current_user=None,
        )
    assert exc.value.code == "product.not_found"


def test_new_products_keep_the_base_product_orderable_by_default() -> None:
    """Decision of 01/12/2026: new products only — the migration changes the
    column default, never the existing rows."""
    payload = ProductCreate(name="Nouveau produit", base_price=Decimal("1000"))
    assert payload.variants_optional is True
    column = Product.__table__.c.variants_optional  # type: ignore[attr-defined]
    assert str(column.server_default.arg) == "true"
