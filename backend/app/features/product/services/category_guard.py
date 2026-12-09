"""Where a category id may be written: never a mirror.

A mirror (``Category.mirror_of_id``) is only a menu entry leading to its
main category. A product, a supplier rule, a discount, a tax or customs
default, a characteristic's scope, a suggestion, a home page tile or a blog
article filed in it would be lost: nothing reads them through a mirror.
Writers call :func:`ensure_not_mirror`; readers handed an id they did not
choose (a preview, a form) call :func:`main_category_id`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.features.product.models.category import Category


def _not_assignable(field: str, category_id: uuid.UUID) -> AppError:
    return AppError(
        code="category.mirror.not_assignable",
        status_code=409,
        message=(
            "A mirror only leads to its main category: choose the main category instead."
        ),
        details={"field": field, "category_id": str(category_id)},
    )


async def ensure_not_mirror(
    session: AsyncSession,
    category_ids: uuid.UUID | Iterable[uuid.UUID] | None,
    *,
    field: str = "category_id",
) -> None:
    """Refuse (``category.mirror.not_assignable``) any of ``category_ids``
    that is a mirror. Unknown ids pass: their own check reports them."""
    if category_ids is None:
        return
    ids = (
        [category_ids]
        if isinstance(category_ids, uuid.UUID)
        else [c for c in category_ids if c is not None]
    )
    if not ids:
        return
    mirror = (
        await session.exec(
            select(Category.id).where(
                col(Category.id).in_(ids), col(Category.mirror_of_id).is_not(None)
            )
        )
    ).first()
    if mirror is not None:
        raise _not_assignable(field, mirror)


async def main_category_id(
    session: AsyncSession, category_id: uuid.UUID | None
) -> uuid.UUID | None:
    """The main category a mirror leads to; any other id unchanged."""
    if category_id is None:
        return None
    target = (
        await session.exec(
            select(Category.mirror_of_id).where(col(Category.id) == category_id)
        )
    ).first()
    return target or category_id


def scope_ids(values: Iterable[object] | None) -> list[uuid.UUID]:
    """The category ids of a stored scope (strings or UUIDs); unreadable
    entries left out (their own validation reports them)."""
    out: list[uuid.UUID] = []
    for value in values or []:
        try:
            out.append(value if isinstance(value, uuid.UUID) else uuid.UUID(str(value)))
        except ValueError:
            continue
    return out


__all__ = ["ensure_not_mirror", "main_category_id", "scope_ids"]
