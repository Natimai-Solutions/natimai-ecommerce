"""Customising a category (``PATCH /admin/categories/{id}``).

The admin's edit and the acceptance of an AI draft (lot 6: the storefront
title, the description, their translations) go through
:func:`apply_category_update`: the same rules (a title equal to the name is
no customisation, translations stamped against the French they translate,
the parent checked, the prices refreshed when a pricing default changes).
``name`` is never written: it is the supplier sync's matching key.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import (
    CATEGORY_FIELDS,
    InvalidTranslations,
    clean_translations,
)
from app.core.errors import AppError
from app.features.product.models.category import Category
from app.features.product.services.category_tree import (
    CategoryCycle,
    Tree,
    check_parent,
    load_tree,
)
from app.features.product.services.related import replace_category_links
from app.tasks.pricing_tasks import schedule_price_refresh

logger = logging.getLogger(__name__)

#: Category fields that feed the price formula (see ``PricingContext``).
PRICING_FIELDS = frozenset(
    {"default_margin_rate_pct", "default_customs_rate_pct", "default_tax_rate_id"}
)
#: The text columns of a category an AI draft may write.
CATEGORY_TEXT_FIELDS: tuple[str, ...] = CATEGORY_FIELDS


def check_category_parent(
    tree: Tree,
    category_id: uuid.UUID | None,
    parent_id: uuid.UUID | None,
) -> None:
    """A parent must exist, be neither merged nor the category itself nor
    one of its descendants."""
    if parent_id is None:
        return
    parent = tree.get(parent_id)
    if parent is None:
        raise AppError(
            code="category.parent.not_found",
            status_code=400,
            message="Parent category not found.",
            details={"field": "parent_id"},
        )
    if parent.merged_into_id is not None:
        raise AppError(
            code="category.parent.merged",
            status_code=409,
            message="The parent category was merged into another one.",
            details={"field": "parent_id", "parent_id": str(parent_id)},
        )
    if category_id is not None:
        try:
            check_parent(tree, category_id, parent_id)
        except CategoryCycle as exc:
            raise AppError(
                code="category.parent.cycle",
                status_code=409,
                message=(
                    "A category cannot be placed under itself or under one of its subcategories."
                ),
                details={"field": "parent_id", "parent_id": str(parent_id)},
            ) from exc


async def apply_category_update(
    session: AsyncSession,
    category: Category,
    fields: dict[str, Any],
    actor_id: uuid.UUID | None,
) -> set[str]:
    """Write ``fields`` (the PATCH payload's set fields) on ``category``;
    commits and refreshes. Returns the names of the fields written."""
    fields = dict(fields)
    category_id = category.id

    if fields.get("is_active") is True and category.merged_into_id is not None:
        raise AppError(
            code="category.merged",
            status_code=409,
            message="This category was merged: it cannot be reactivated.",
            details={
                "category_id": str(category_id),
                "merged_into_id": str(category.merged_into_id),
            },
        )

    if "display_name" in fields and fields["display_name"] is not None:
        # Un titre vide ou égal au nom n'est pas une personnalisation.
        cleaned = fields["display_name"].strip()
        fields["display_name"] = (
            cleaned if cleaned and cleaned != category.name else None
        )

    if "translations" in fields:
        source = {f: fields.get(f, getattr(category, f, None)) for f in CATEGORY_FIELDS}
        try:
            fields["translations"] = clean_translations(
                fields["translations"],
                previous=category.translations,
                source_values=source,
                fields=CATEGORY_FIELDS,
            )
        except InvalidTranslations as exc:
            raise AppError(
                code="category.translations.invalid",
                status_code=400,
                message="Invalid translations.",
                details={"field": "translations"},
            ) from exc

    if "parent_id" in fields and fields["parent_id"] != category.parent_id:
        check_category_parent(
            await load_tree(session), category.id, fields["parent_id"]
        )

    suggested = fields.pop("suggested_category_ids", None)
    if suggested is not None:
        known = set(
            (
                await session.exec(
                    select(Category.id).where(col(Category.id).in_(list(suggested)))
                )
            ).all()
        )
        unknown = [str(s) for s in suggested if s not in known]
        if unknown:
            raise AppError(
                code="category.suggested.unknown",
                status_code=400,
                message="Category not found.",
                details={"field": "suggested_category_ids"},
            )
        await replace_category_links(session, category.id, list(suggested))

    for name, value in fields.items():
        setattr(category, name, value)
    category.modify_by_id = actor_id
    session.add(category)
    await session.commit()
    await session.refresh(category)
    logger.info(
        "Admin updated category: category_id=%s fields=%s", category_id, sorted(fields)
    )
    if (PRICING_FIELDS | {"parent_id"}) & set(fields):
        # Margin, customs or tax default changed — or the parent they are
        # inherited from: the list prices of the category's products (the
        # sub-categories' included) are stale until refreshed.
        await schedule_price_refresh(
            reason="category_pricing_defaults", category_id=category_id
        )
    return set(fields)


__all__ = [
    "CATEGORY_TEXT_FIELDS",
    "PRICING_FIELDS",
    "apply_category_update",
    "check_category_parent",
]
