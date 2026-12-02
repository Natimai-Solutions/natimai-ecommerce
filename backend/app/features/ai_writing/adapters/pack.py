"""Configurations (« packs »): the name, summary and long text of a set of
products sold together, and the note of each component (lot 6, step 2).

The facts are the components only (name, brand, key characteristics,
quantity, required or optional), the brand the configuration is shown with
and the discount when bought whole: never a price, a stock or a supplier
reference. Saved through ``pack_update`` (the admin's own save path).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import PACK_FIELDS, PACK_ITEM_FIELDS
from app.features.ai_writing.adapters._text import SheetBuilder, TextAdapter
from app.features.ai_writing.facts import FactSheet, load_product_facts
from app.features.ai_writing.registry import FieldSpec
from app.features.product.models.brand import Brand
from app.features.product.models.pack import Pack, PackItem
from app.features.product.models.product import Product
from app.features.product.services.pack_update import (
    update_pack_item_texts,
    update_pack_texts,
)
from app.features.product.services.packs import pack_items
from app.features.user.models.user import User

#: Key characteristics of one component on a configuration's sheet.
ITEM_SPECS_MAX = 6
#: Facts of the component's own product on a component's sheet.
PRODUCT_FACTS_MAX = 45

PACK_FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec("name", 120, single_line=True),
    FieldSpec("summary", 300),
    FieldSpec("description", 20000, html=True),
)
PACK_ITEM_FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec("note", 160, single_line=True),
)


def _pct(value: Any) -> str:
    number = Decimal(str(value or 0)).normalize()
    return f"{number:f}".replace(".", ",")


async def _brand_name(session: AsyncSession, brand_id: Any) -> str | None:
    if brand_id is None:
        return None
    brand = await session.get(Brand, brand_id)
    return brand.name if brand is not None else None


async def _components(
    session: AsyncSession, pack_id: uuid.UUID
) -> list[tuple[PackItem, Product]]:
    items = await pack_items(session, pack_id)
    ids = [i.product_id for i in items]
    if not ids:
        return []
    products = {
        p.id: p
        for p in (
            await session.exec(select(Product).where(col(Product.id).in_(ids)))
        ).all()
    }
    return [(i, products[i.product_id]) for i in items if i.product_id in products]


async def pack_sheet(
    session: AsyncSession,
    pack: Pack,
    current: dict[str, Any],
    *,
    human_facts: str | None = None,
) -> FactSheet:
    """The facts of a configuration: its brand, its discount, each
    component (quantity, role, brand, key characteristics, note)."""
    from app.features.product.services.key_specs import compute_key_specs

    sheet = SheetBuilder("pack")
    sheet.add(
        "Marque associée", await _brand_name(session, pack.brand_id), identity=True
    )
    if Decimal(str(pack.discount_pct or 0)) > 0:
        sheet.add(
            "Remise sur l'ensemble acheté complet", f"{_pct(pack.discount_pct)} %"
        )
    for item, product in await _components(session, pack.id):
        role = "Élément optionnel" if item.is_optional else "Élément requis"
        sheet.add(role, f"{item.quantity} × {product.name}")
        sheet.add(
            f"{product.name} — marque",
            await _brand_name(session, product.brand_id) or product.manufacturer,
        )
        for tile in (await compute_key_specs(session, product))[:ITEM_SPECS_MAX]:
            sheet.add(f"{product.name} — {tile.label}", tile.value)
        sheet.add(f"{product.name} — rôle dans l'ensemble", item.note, source="admin")
        sheet.linked.append(product.name)
        if product.vendor_part_number:
            sheet.linked.append(product.vendor_part_number)
    return sheet.build(current, human_facts=human_facts)


class PackAdapter(TextAdapter):
    entity_type = "pack"
    task = "pack_copy"
    advise_task = "pack_advice"
    modes = ("fill", "advise")
    advice_kinds = ("proofread",)
    fields = PACK_FIELD_SPECS
    translation_fields = PACK_FIELDS
    translation_html = ("description",)
    not_found_code = "pack.not_found"
    not_found_message = "Configuration not found."
    model = Pack
    subject = "a configuration (a set of products sold together)"
    thin_code = "no_items"
    hints = {
        "name": "The configuration's name.",
        "summary": "One or two sentences: what the set does and for whom.",
        "description": "The configuration page's long text.",
    }

    async def sheet(
        self, session: AsyncSession, entity: Any, *, human_facts: str | None = None
    ) -> FactSheet:
        return await pack_sheet(
            session, entity, self.current_texts(entity), human_facts=human_facts
        )

    def thin_data(self, sheet: FactSheet, min_facts: int) -> bool:
        """No component and no fact typed by a person."""
        del min_facts
        return not sheet.linked and not sheet.human

    async def save(
        self, session: AsyncSession, entity: Any, kept: dict[str, Any], actor: User
    ) -> None:
        await update_pack_texts(session, entity, kept)

    async def save_translations(
        self,
        session: AsyncSession,
        entity: Any,
        translations: dict[str, Any],
        actor: User,
    ) -> None:
        await update_pack_texts(session, entity, translations=translations)

    async def glossary_terms(
        self, session: AsyncSession, entity: Any
    ) -> list[str | None]:
        terms: list[str | None] = [await _brand_name(session, entity.brand_id)]
        for _item, product in await _components(session, entity.id):
            terms.extend([product.manufacturer, product.vendor_part_number])
        return terms


class PackItemAdapter(TextAdapter):
    entity_type = "pack_item"
    task = "pack_item_note"
    fields = PACK_ITEM_FIELD_SPECS
    translation_fields = PACK_ITEM_FIELDS
    not_found_code = "pack.item_not_found"
    not_found_message = "This component of the configuration no longer exists."
    model = PackItem
    subject = "one component of a configuration"
    hints = {"note": "What this component is for in the set."}

    async def sheet(
        self, session: AsyncSession, entity: Any, *, human_facts: str | None = None
    ) -> FactSheet:
        """The configuration (name, brand, the other components), the
        component's role and quantity, then its product's own facts."""
        pack = await session.get(Pack, entity.pack_id)
        product = await session.get(Product, entity.product_id)
        if pack is None or product is None:
            raise LookupError("pack item without its pack or product")
        sheet = SheetBuilder("pack_item")
        sheet.add("Configuration", pack.name, source="admin", identity=True)
        sheet.add(
            "Marque associée", await _brand_name(session, pack.brand_id), identity=True
        )
        sheet.add(
            "Rôle",
            f"{'optionnel' if entity.is_optional else 'requis'}, quantité {entity.quantity}",
            identity=True,
        )
        for item, other in await _components(session, pack.id):
            if item.id != entity.id:
                sheet.add("Autre élément de la configuration", other.name)
        facts = await load_product_facts(session, product)
        sheet.extend(
            facts.facts[:PRODUCT_FACTS_MAX],
            skip={
                "Titre actuel",
                "Champs déjà relus par un humain",
                "Catégorie fournisseur",
            },
        )
        sheet.linked.extend([product.name, *facts.linked])
        sheet.suspicious = sheet.suspicious or facts.suspicious
        return sheet.build(self.current_texts(entity), human_facts=human_facts)

    async def save(
        self, session: AsyncSession, entity: Any, kept: dict[str, Any], actor: User
    ) -> None:
        await update_pack_item_texts(session, entity, kept)

    async def save_translations(
        self,
        session: AsyncSession,
        entity: Any,
        translations: dict[str, Any],
        actor: User,
    ) -> None:
        await update_pack_item_texts(session, entity, translations=translations)

    async def source_label(self, session: AsyncSession, entity: Any) -> str:
        product = await session.get(Product, entity.product_id)
        pack = await session.get(Pack, entity.pack_id)
        names = [pack.name if pack else None, product.name if product else None]
        return " · ".join(n for n in names if n)

    async def glossary_terms(
        self, session: AsyncSession, entity: Any
    ) -> list[str | None]:
        product = await session.get(Product, entity.product_id)
        if product is None:
            return []
        return [product.manufacturer, product.vendor_part_number]


__all__ = [
    "PACK_FIELD_SPECS",
    "PACK_ITEM_FIELD_SPECS",
    "PackAdapter",
    "PackItemAdapter",
    "pack_sheet",
]
