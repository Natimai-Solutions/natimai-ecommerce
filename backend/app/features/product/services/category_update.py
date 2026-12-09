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
from dataclasses import replace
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
from app.features.product.services.category_guard import ensure_not_mirror
from app.features.product.services.category_tree import (
    CategoryCycle,
    CategoryNode,
    Tree,
    check_parent,
    lineage_ids,
    load_tree,
    navigation_cycle,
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


#: What a mirror never carries: it leads to its main category, which holds
#: the products, the prices and the description.
MIRROR_LOCKED_FIELDS = PRICING_FIELDS | {"description", "suggested_category_ids"}


def _placed(
    tree: Tree,
    category_id: uuid.UUID | None,
    parent_id: uuid.UUID | None,
    mirror_of_id: uuid.UUID | None,
) -> Tree:
    """The tree once ``category_id`` (a new one when ``None``) sits under
    ``parent_id`` and, for a mirror, leads to ``mirror_of_id``."""
    placed = dict(tree)
    if category_id is not None and category_id in tree:
        placed[category_id] = replace(
            tree[category_id], parent_id=parent_id, mirror_of_id=mirror_of_id
        )
    else:
        new_id = category_id or uuid.uuid4()
        placed[new_id] = CategoryNode(
            id=new_id,
            parent_id=parent_id,
            name="",
            title="",
            is_active=True,
            merged_into_id=None,
            default_tax_rate_id=None,
            default_customs_rate_pct=None,
            default_margin_rate_pct=None,
            mirror_of_id=mirror_of_id,
        )
    return placed


def check_navigation(tree: Tree) -> None:
    """Refuse a tree where a storefront listing would contain itself
    through a mirror (``category.mirror.cycle``)."""
    if navigation_cycle(tree):
        raise AppError(
            code="category.mirror.cycle",
            status_code=409,
            message="This placement would make a category list itself through its mirrors.",
            details={"field": "parent_id"},
        )


def check_category_parent(
    tree: Tree,
    category_id: uuid.UUID | None,
    parent_id: uuid.UUID | None,
) -> None:
    """A parent must exist, be neither merged nor a mirror nor the category
    itself nor one of its descendants; and the move must not make a listing
    contain itself through a mirror."""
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
    if parent.mirror_of_id is not None:
        raise AppError(
            code="category.parent.mirror",
            status_code=409,
            message="A mirror cannot contain subcategories.",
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
    current = tree.get(category_id) if category_id is not None else None
    placed = _placed(
        tree,
        category_id,
        parent_id,
        current.mirror_of_id if current is not None else None,
    )
    check_navigation(placed)
    # Moving a main category (or a branch holding it) under the parent of
    # one of its mirrors would show it twice there.
    duplicates = set(_redundant_mirrors(placed)) - set(_redundant_mirrors(tree))
    if duplicates:
        raise AppError(
            code="category.mirror.redundant",
            status_code=409,
            message=(
                "This parent already shows the main category: the mirror would be a duplicate."
            ),
            details={
                "field": "parent_id",
                "parent_id": str(parent_id),
                "mirror_ids": sorted(str(m) for m in duplicates),
            },
        )


def check_mirror(
    tree: Tree,
    mirror_id: uuid.UUID | None,
    parent_id: uuid.UUID | None,
    target_id: uuid.UUID,
) -> None:
    """A mirror (``mirror_id``, ``None`` while being created) under
    ``parent_id`` leading to ``target_id``: the target is a main category,
    neither merged nor the mirror itself; the parent is a real category
    that does not already show the target; no loop follows."""
    target = tree.get(target_id)
    if target is None:
        raise AppError(
            code="category.mirror.target_not_found",
            status_code=400,
            message="Main category not found.",
            details={"field": "mirror_of_id"},
        )
    if (
        target_id == mirror_id
        or target.merged_into_id is not None
        or target.mirror_of_id is not None
    ):
        raise AppError(
            code="category.mirror.target_invalid",
            status_code=409,
            message=(
                "The main category of a mirror must be a main category, "
                "neither merged nor a mirror itself."
            ),
            details={"field": "mirror_of_id", "mirror_of_id": str(target_id)},
        )
    if parent_id is None:
        raise AppError(
            code="category.mirror.parent_required",
            status_code=400,
            message="A mirror must be placed under a parent category.",
            details={"field": "parent_id"},
        )
    # The parent already lists the target (it is one of its ancestors), or
    # a mirror of the same target already sits there: a duplicate entry.
    duplicate = any(
        node.mirror_of_id == target_id
        and node.parent_id == parent_id
        and node.id != mirror_id
        and node.merged_into_id is None
        for node in tree.values()
    )
    if parent_id in lineage_ids(tree, target_id) or duplicate:
        raise AppError(
            code="category.mirror.redundant",
            status_code=409,
            message=(
                "This parent already shows the main category: the mirror would be a duplicate."
            ),
            details={"field": "parent_id", "parent_id": str(parent_id)},
        )
    mirror_key = mirror_id or uuid.uuid4()
    current = tree.get(mirror_key)
    as_mirror = _placed(
        tree, mirror_key, current.parent_id if current else None, target_id
    )
    check_category_parent(as_mirror, mirror_key, parent_id)


def _redundant_mirrors(tree: Tree) -> list[uuid.UUID]:
    """Mirrors whose parent already shows their main category, or that
    repeat another mirror of the same category under the same parent."""
    out: list[uuid.UUID] = []
    seen: set[tuple[uuid.UUID | None, uuid.UUID]] = set()
    for node in sorted(tree.values(), key=lambda n: str(n.id)):
        if node.mirror_of_id is None or node.merged_into_id is not None:
            continue
        key = (node.parent_id, node.mirror_of_id)
        if node.parent_id in lineage_ids(tree, node.mirror_of_id) or key in seen:
            out.append(node.id)
        seen.add(key)
    return out


def check_merged_tree(tree: Tree, source_id: uuid.UUID, target_id: uuid.UUID) -> None:
    """Merging ``source_id`` into ``target_id`` moves the source's children
    under the target and makes the source's mirrors lead to the target:
    refuse it when a mirror would then duplicate an entry its parent
    already shows, or a listing would contain itself."""
    merged: Tree = {}
    for node_id, node in tree.items():
        changes: dict[str, Any] = {}
        if node.parent_id == source_id:
            changes["parent_id"] = target_id
        if node.mirror_of_id == source_id:
            changes["mirror_of_id"] = target_id
        if node_id == source_id:
            changes["merged_into_id"] = target_id
            changes["parent_id"] = None
        merged[node_id] = replace(node, **changes) if changes else node
    # Only what the merge itself creates: a duplicate left from before must
    # not block every merge.
    before = set(_redundant_mirrors(tree))
    redundant = [m for m in _redundant_mirrors(merged) if m not in before]
    if redundant:
        raise AppError(
            code="category.mirror.redundant",
            status_code=409,
            message=(
                "This parent already shows the main category: the mirror would be a duplicate."
            ),
            details={"mirror_ids": [str(m) for m in redundant]},
        )
    check_navigation(merged)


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

    if category.mirror_of_id is not None:
        locked = sorted(
            name
            for name in MIRROR_LOCKED_FIELDS & set(fields)
            if fields[name] not in (None, [], "")
        )
        if locked:
            raise AppError(
                code="category.mirror.not_editable",
                status_code=409,
                message="This setting belongs to the main category, not to its mirror.",
                details={"field": locked[0]},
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
        tree = await load_tree(session)
        if category.mirror_of_id is not None:
            check_mirror(tree, category.id, fields["parent_id"], category.mirror_of_id)
        else:
            check_category_parent(tree, category.id, fields["parent_id"])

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
        await ensure_not_mirror(
            session, list(suggested), field="suggested_category_ids"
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
    if category.mirror_of_id is None and (PRICING_FIELDS | {"parent_id"}) & set(fields):
        # Margin, customs or tax default changed — or the parent they are
        # inherited from: the list prices of the category's products (the
        # sub-categories' included) are stale until refreshed.
        await schedule_price_refresh(
            reason="category_pricing_defaults", category_id=category_id
        )
    return set(fields)


__all__ = [
    "CATEGORY_TEXT_FIELDS",
    "MIRROR_LOCKED_FIELDS",
    "PRICING_FIELDS",
    "apply_category_update",
    "check_category_parent",
    "check_merged_tree",
    "check_mirror",
    "check_navigation",
]
