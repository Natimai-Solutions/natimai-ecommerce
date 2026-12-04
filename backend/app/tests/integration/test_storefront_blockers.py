"""Integration (real DB): the admin listing says why the storefront hides a
product — and says nothing for the ones it lists.

December 2026: a manual article with a supplier showed « Visible » in the
admin (its content was ready) while the storefront hid it (an import price
with no weight). The « Vitrine » column now reads the storefront's own gates.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.product.models.product import PricingMode, Product
from app.features.product.services.publication import (
    known_currencies,
    storefront_blockers,
    storefront_ready_condition,
)


def _product(name: str, **extra: Any) -> Product:
    values: dict[str, Any] = {
        "name": name,
        "base_price": Decimal("10000"),
        "cost_amount": Decimal("8000"),
        "cost_currency": "XPF",
        "weight": 2.0,
        "customs_rate_pct": Decimal("5"),
        "pricing_mode": PricingMode.IMPORT,
    }
    values.update(extra)
    return Product(**values)


async def _load(session: AsyncSession, ids: list[Any]) -> list[Product]:
    return list(
        (await session.exec(select(Product).where(col(Product.id).in_(ids)))).all()
    )


@pytest.mark.asyncio
async def test_each_hidden_product_says_why(db_session: AsyncSession) -> None:
    products = {
        "ok": _product("Prêt"),
        "no_weight": _product("Sans poids", weight=None),
        "no_customs": _product("Sans douane", customs_rate_pct=None),
        "draft": _product("Brouillon", is_draft=True),
        "waiting": _product("Ligne fournisseur", is_supplier_managed=True),
        "as_is": _product(
            "Publié tel quel",
            is_supplier_managed=True,
            published_without_enrichment=True,
        ),
        "fixed_zero": _product(
            "Prix fixe vide", pricing_mode=PricingMode.FIXED, base_price=Decimal("0")
        ),
        "domestic": _product(
            "Local",
            pricing_mode=PricingMode.DOMESTIC,
            weight=None,
            customs_rate_pct=None,
        ),
        "off": _product("Désactivé", is_admin_active=False),
        "quote": _product("Sur devis", sale_mode="quote", weight=None),
        "no_rate": _product("Coût en devise inconnue", cost_currency="ZZZ"),
        "draft_parent": _product("Parent brouillon", is_draft=True),
        "listed_parent": _product("Parent listé"),
    }
    products["orphan_variant"] = _product(
        "Variante d'un brouillon", parent_product_id=products["draft_parent"].id
    )
    products["variant"] = _product(
        "Variante d'un parent listé", parent_product_id=products["listed_parent"].id
    )
    db_session.add_all(products.values())
    ids = {key: p.id for key, p in products.items()}
    await db_session.commit()

    loaded = await _load(db_session, list(ids.values()))
    blockers = await storefront_blockers(db_session, loaded)
    said = {key: blockers[product_id] for key, product_id in ids.items()}
    assert said == {
        "ok": [],
        "no_weight": ["weight_missing"],
        "no_customs": ["customs_rate_unresolved"],
        "draft": ["draft"],
        "waiting": ["not_enriched"],
        "as_is": [],
        "fixed_zero": ["fixed_price_missing"],
        "domestic": [],
        "off": ["inactive"],
        "quote": [],
        "no_rate": ["currency_rate_missing"],
        "draft_parent": ["draft"],
        "listed_parent": [],
        "orphan_variant": ["parent_hidden"],
        "variant": [],
    }

    # The admin's « Masqués » filter reads the same rule as the column:
    # findable and buyable ⇔ nothing to say.
    currencies = await known_currencies(db_session)
    assert currencies is not None
    ready = set(
        (
            await db_session.exec(
                select(col(Product.id)).where(
                    col(Product.id).in_(list(ids.values())),
                    storefront_ready_condition(currencies),
                )
            )
        ).all()
    )
    assert ready == {i for i in ids.values() if not blockers[i]}
