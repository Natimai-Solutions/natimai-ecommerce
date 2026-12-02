"""Key-spec tiles of the product page (« Core Ultra 5 », « 16 Go », « 512 Go », « 14" »).

Which specs are highlighted, and in what order, is data: ``highlight_rank`` on
the spec definitions (admin-editable, seeded from spec_definitions.yaml). A
product shows the first ``MAX_KEY_SPECS`` highlighted specs it actually has a
projected value for, so a tile never shows an invented or empty value.
"""

from __future__ import annotations

import re
import uuid
from decimal import Decimal
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.product.models.product import Product
from app.features.product.models.product_spec import (
    SPEC_SOURCE_MANUAL,
    ProductKeySpec,
    ProductSpec,
    SpecRowRef,
    VariantSpecOverride,
)
from app.features.product.services.category_tree import category_lineage
from app.features.product.services.spec_projection import (
    build_alias_index_from_defs,
    get_effective_spec_definitions,
    iter_matched_specs,
)

MAX_KEY_SPECS = 4

_TRAILING_PARENS = re.compile(r"\s*\([^)]*\)\s*$")


def tile_label(label_fr: str) -> str:
    """« Mémoire RAM (Go) » → « Mémoire RAM » : the unit is already in the value."""
    return _TRAILING_PARENS.sub("", label_fr).strip() or label_fr


def _french_number(value: Decimal) -> str:
    """16 → « 16 », 15.6000 → « 15,6 » (French decimal comma, no trailing zeros)."""
    normalized = value.normalize()
    text = f"{normalized:f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def format_numeric(value: Decimal, unit: str | None) -> str:
    """Storefront wording of a projected numeric value, in its canonical unit."""
    if unit == "GB":
        if value >= 1024:
            return f"{_french_number(value / Decimal(1024))} To"
        return f"{_french_number(value)} Go"
    if unit == "inch":
        return f"{_french_number(value)} pouces"
    if unit:
        return f"{_french_number(value)} {unit}"
    return _french_number(value)


def format_text(raw_value: str | None, projected: str | None) -> str | None:
    """Supplier's wording when available, else the (lowercased) projection."""
    if raw_value and raw_value.strip():
        return raw_value.strip()
    if projected:
        return projected[:1].upper() + projected[1:]
    return None


def select_key_specs(
    defs: list[dict[str, Any]],
    stored: dict[str, ProductSpec],
    raw_values: dict[str, str],
    *,
    limit: int = MAX_KEY_SPECS,
) -> list[ProductKeySpec]:
    """Highlighted specs in rank order, keeping only those the product has."""
    highlighted = sorted(
        (d for d in defs if d.get("highlight_rank") is not None),
        key=lambda d: (d["highlight_rank"], d["key"]),
    )
    tiles: list[ProductKeySpec] = []
    for spec_def in highlighted:
        row = stored.get(spec_def["key"])
        if row is None:
            continue
        value = display_value(row, spec_def, raw_values.get(spec_def["key"]))
        if not value:
            continue
        tiles.append(
            ProductKeySpec(
                key=spec_def["key"], label=tile_label(spec_def["label_fr"]), value=value
            )
        )
        if len(tiles) == limit:
            break
    return tiles


def same_value(a: ProductSpec, b: ProductSpec) -> bool:
    """Two rows that say the same thing (a variant repeating its parent)."""
    if a.value_numeric is not None or b.value_numeric is not None:
        return (
            a.value_numeric is not None
            and b.value_numeric is not None
            and Decimal(a.value_numeric) == Decimal(b.value_numeric)
        )
    return (a.value_text or "") == (b.value_text or "")


def display_value(
    row: ProductSpec, spec_def: dict[str, Any], raw_value: str | None = None
) -> str | None:
    """Storefront wording of a stored spec row."""
    if row.value_numeric is not None:
        return format_numeric(
            Decimal(row.value_numeric), row.unit or spec_def.get("unit")
        )
    return format_text(raw_value, row.value_text)


async def _rows(
    session: AsyncSession,
    product_id: uuid.UUID,
    *,
    keys: list[str] | None = None,
    source: str | None = None,
) -> dict[str, ProductSpec]:
    query = select(ProductSpec).where(col(ProductSpec.product_id) == product_id)
    if keys is not None:
        query = query.where(col(ProductSpec.spec_key).in_(keys))
    if source is not None:
        query = query.where(col(ProductSpec.source) == source)
    return {row.spec_key: row for row in (await session.exec(query)).all()}


async def variant_own_specs(
    session: AsyncSession,
    parent_id: uuid.UUID,
    variant_id: uuid.UUID,
    *,
    keys: list[str] | None = None,
) -> dict[str, ProductSpec]:
    """The variant's own values (typed in the variants panel, ``manual``)
    that differ from its parent's: what the variant changes."""
    own = await _rows(session, variant_id, keys=keys, source=SPEC_SOURCE_MANUAL)
    if not own:
        return {}
    inherited = await _rows(session, parent_id, keys=list(own))
    return {
        key: row
        for key, row in own.items()
        if key not in inherited or not same_value(inherited[key], row)
    }


async def _raw_values(
    session: AsyncSession, product: Product, defs: list[dict[str, Any]]
) -> dict[str, str]:
    """The supplier's wording of each matched spec (the projection
    lowercases text values)."""
    raw_values: dict[str, str] = {}
    for spec_def, raw in iter_matched_specs(
        product.technical_specifications or [],
        supplier_category=product.supplier_category or None,
        category_id=await category_lineage(session, product.category_id) or None,
        alias_index=build_alias_index_from_defs(defs),
    ):
        raw_values.setdefault(spec_def["key"], raw)
    return raw_values


async def compute_key_specs(
    session: AsyncSession, product: Product
) -> list[ProductKeySpec]:
    """Key-spec tiles for one product (empty list when nothing is highlighted).

    A variant shows its parent's tiles, with the values it has of its own
    (typed in the variants panel) in place of the parent's, plus the
    highlighted specs only the variant has.
    """
    defs = await get_effective_spec_definitions(session)
    keys = [d["key"] for d in defs if d.get("highlight_rank") is not None]
    if not keys:
        return []

    parent: Product | None = None
    if product.parent_product_id is not None:
        parent = await session.get(Product, product.parent_product_id)
    base = parent or product

    stored = await _rows(session, base.id, keys=keys)
    own: dict[str, ProductSpec] = {}
    if parent is not None:
        own = await variant_own_specs(session, parent.id, product.id, keys=keys)
        stored.update(own)
    if not stored:
        return []

    raw_values = await _raw_values(session, base, defs)
    for key in own:
        # The parent's wording describes the parent's value, not this one.
        raw_values.pop(key, None)
    return select_key_specs(defs, stored, raw_values)


async def compute_variant_spec_overrides(
    session: AsyncSession, parent: Product, variant: Product
) -> list[VariantSpecOverride]:
    """What the variant changes in its parent's characteristics table.

    One entry per value of its own (``manual``, differing from the parent's),
    in the spec definitions' order, naming the parent's table rows
    (``technical_specifications``, by group and name) it replaces; an entry
    that replaces nothing is a characteristic only the variant has.
    """
    own = await variant_own_specs(session, parent.id, variant.id)
    if not own:
        return []
    defs = await get_effective_spec_definitions(session)
    alias_index = build_alias_index_from_defs(defs)
    lineage = await category_lineage(session, parent.category_id) or None

    replaces: dict[str, list[SpecRowRef]] = {}
    for item in parent.technical_specifications or []:
        if not isinstance(item, dict):
            continue
        for spec_def, _raw in iter_matched_specs(
            [item],
            supplier_category=parent.supplier_category or None,
            category_id=lineage,
            alias_index=alias_index,
        ):
            if spec_def["key"] not in own:
                continue
            name = item.get("name") or item.get("label") or item.get("feature") or ""
            replaces.setdefault(spec_def["key"], []).append(
                SpecRowRef(
                    group=str(item.get("group") or "").strip(),
                    name=str(name).strip(),
                )
            )

    overrides: list[VariantSpecOverride] = []
    for spec_def in defs:
        row = own.get(spec_def["key"])
        if row is None:
            continue
        value = display_value(row, spec_def)
        if not value:
            continue
        overrides.append(
            VariantSpecOverride(
                key=spec_def["key"],
                label=tile_label(spec_def["label_fr"]),
                value=value,
                replaces=replaces.get(spec_def["key"], []),
            )
        )
    return overrides
