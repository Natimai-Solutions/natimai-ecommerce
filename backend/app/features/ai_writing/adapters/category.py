"""Categories: the storefront title and the short description (lot 6,
step 2).

The facts are what the catalogue holds under the category (its products on
sale and those of its sub-categories): how many, their brands, the ranges of
their characteristics, a few names, and the category's place in the tree.
Never a price, a margin or a supplier mapping. Saved through
``category_update`` (the admin's own ``PATCH`` path).
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import CATEGORY_FIELDS
from app.features.ai_writing.adapters._text import SheetBuilder, TextAdapter
from app.features.ai_writing.facts import FactSheet, _spec_ranges
from app.features.ai_writing.registry import FieldSpec
from app.features.product.models.brand import Brand
from app.features.product.models.category import Category
from app.features.product.models.product import Product
from app.features.product.services.category_update import apply_category_update
from app.features.user.models.user import User

#: Brands, characteristic ranges and product names listed, at most.
BRANDS_MAX = 10
RANGES_MAX = 12
SAMPLES_MAX = 6
#: Products read for the ranges, at most.
PRODUCTS_READ_MAX = 500

CATEGORY_FIELD_SPECS: tuple[FieldSpec, ...] = (
    FieldSpec("display_name", 100, single_line=True),
    FieldSpec("description", 500),
)


async def category_sheet(
    session: AsyncSession,
    category: Category,
    current: dict[str, Any],
    *,
    human_facts: str | None = None,
) -> FactSheet:
    from app.features.product.crud.product import crud_product
    from app.features.product.services.category_tree import (
        load_tree,
        path_titles,
        product_in_category_condition,
    )

    tree = await load_tree(session)
    sheet = SheetBuilder("category")
    sheet.add("Nom interne de la catégorie", category.name, identity=True)
    path = path_titles(tree, category.id) if category.id in tree else []
    if len(path) > 1:
        sheet.add("Place dans le catalogue", " › ".join(path), identity=True)
    children = sorted(
        node.title
        for node in tree.values()
        if node.parent_id == category.id and node.is_active and not node.merged_into_id
    )
    sheet.add("Sous-catégories", ", ".join(children))
    products = list(
        (
            await session.exec(
                select(Product)
                .where(
                    product_in_category_condition(category.id),
                    *crud_product.storefront_conditions(),
                )
                .order_by(col(Product.name), col(Product.id))
                .limit(PRODUCTS_READ_MAX)
            )
        ).all()
    )
    if products:
        sheet.add("Nombre de produits en vente", len(products))
    brand_ids = Counter(p.brand_id for p in products if p.brand_id is not None)
    names: dict[Any, str] = {}
    if brand_ids:
        names = dict(
            (
                await session.exec(
                    select(col(Brand.id), col(Brand.name)).where(
                        col(Brand.id).in_(list(brand_ids))
                    )
                )
            ).all()
        )
    brands = [names[b] for b, _n in brand_ids.most_common(BRANDS_MAX) if b in names]
    if not brands:
        brands = [
            m
            for m, _n in Counter(
                p.manufacturer for p in products if p.manufacturer
            ).most_common(BRANDS_MAX)
        ]
    sheet.add("Marques", ", ".join(brands))
    ranges, _lines = await _spec_ranges(session, [p.id for p in products])
    for label, span in ranges[:RANGES_MAX]:
        sheet.add(f"Plage — {label}", span)
    for product in products[:SAMPLES_MAX]:
        sheet.add("Exemple de produit", product.name)
        sheet.linked.append(product.name)
    refurbished = sum(
        1 for p in products if str(getattr(p, "condition", "")) == "refurbished"
    )
    if refurbished:
        sheet.add(
            "Neuf / reconditionné", f"{len(products) - refurbished} / {refurbished}"
        )
    return sheet.build(current, human_facts=human_facts)


class CategoryAdapter(TextAdapter):
    entity_type = "category"
    task = "category_copy"
    fields = CATEGORY_FIELD_SPECS
    translation_fields = CATEGORY_FIELDS
    not_found_code = "category.not_found"
    not_found_message = "Unknown category."
    model = Category
    subject = "a category of the catalogue"
    thin_code = "no_products"
    hints = {
        "display_name": "The category's storefront title.",
        "description": "Two or three sentences on what the category holds.",
    }

    async def sheet(
        self, session: AsyncSession, entity: Any, *, human_facts: str | None = None
    ) -> FactSheet:
        return await category_sheet(
            session, entity, self.current_texts(entity), human_facts=human_facts
        )

    async def save(
        self, session: AsyncSession, entity: Any, kept: dict[str, Any], actor: User
    ) -> None:
        await apply_category_update(session, entity, dict(kept), actor.id)

    async def save_translations(
        self,
        session: AsyncSession,
        entity: Any,
        translations: dict[str, Any],
        actor: User,
    ) -> None:
        await apply_category_update(
            session, entity, {"translations": translations}, actor.id
        )

    async def source_label(self, session: AsyncSession, entity: Any) -> str:
        del session
        return str(entity.display_name or entity.name)


__all__ = ["CATEGORY_FIELD_SPECS", "CategoryAdapter", "category_sheet"]
