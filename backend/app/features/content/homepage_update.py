"""Saving the texts of the homepage: a section's texts and the homepage's
title and description for search engines.

The admin's routes (``PUT /admin/homepage-blocks/{id}``, ``PUT
/admin/homepage/seo``) and the acceptance of an AI draft (lot 6) go through
the same functions: :func:`with_translations` (the free text cleaned by
``clean_html``, the translations by ``clean_html_translations`` and stamped
against the French they translate) and :func:`save_seo`.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import (
    HOMEPAGE_BLOCK_FIELDS,
    InvalidTranslations,
    clean_translations,
)
from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.core.html_clean import clean_html, clean_html_translations
from app.features.content.models import (
    HOMEPAGE_SEO_FIELDS,
    HomepageBlock,
    HomepageBlockWrite,
    HomepageSeo,
    HomepageSeoWrite,
)

#: The text columns of a section an AI draft may write.
HOMEPAGE_BLOCK_TEXT_FIELDS: tuple[str, ...] = HOMEPAGE_BLOCK_FIELDS


def _invalid(exc: InvalidTranslations) -> AppError:
    return AppError(
        code="homepage.translations",
        status_code=400,
        message="Invalid translations.",
        details={"field": "translations", "problem": str(exc)},
    )


def with_translations(
    body: HomepageBlockWrite, *, previous: dict[str, Any] | None
) -> dict[str, Any]:
    """The payload with its translations validated and stamped (R9 / T3)."""
    data = body.model_dump()
    data["body_html"] = clean_html(data.get("body_html"))
    try:
        data["translations"] = clean_translations(
            clean_html_translations(body.translations, ("body_html",)),
            # Cleaned too: cleaning a legacy text alone is not an edit, so it
            # never marks a stale translation as up to date.
            previous=clean_html_translations(previous, ("body_html",)),
            source_values=data,
            fields=HOMEPAGE_BLOCK_FIELDS,
        )
    except InvalidTranslations as exc:
        raise _invalid(exc) from exc
    return data


def write_of(block: HomepageBlock) -> HomepageBlockWrite:
    """The payload of ``block`` as it is stored (its items aside: an AI
    accept writes texts only)."""
    return HomepageBlockWrite.model_validate(
        {
            name: getattr(block, name)
            for name in HomepageBlockWrite.model_fields
            if name != "items" and hasattr(block, name)
        }
    )


async def update_block_texts(
    session: AsyncSession,
    block: HomepageBlock,
    actor_id: uuid.UUID | None,
    values: dict[str, Any] | None = None,
    *,
    translations: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Write some texts of a section and / or its translations, the rest as
    stored, through :func:`with_translations`. Commits."""
    body = write_of(block)
    for field, value in (values or {}).items():
        if field not in HOMEPAGE_BLOCK_TEXT_FIELDS:
            raise ValueError(f"not a homepage block text field: {field}")
        setattr(body, field, value)
    if translations is not None:
        body.translations = translations
    data = with_translations(body, previous=block.translations)
    for field in (*HOMEPAGE_BLOCK_TEXT_FIELDS, "translations"):
        setattr(block, field, data[field])
    block.modify_at = utcnow()
    block.modify_by_id = actor_id
    session.add(block)
    await session.commit()
    await session.refresh(block)


async def save_seo(
    session: AsyncSession, body: HomepageSeoWrite, actor_id: uuid.UUID | None
) -> HomepageSeo:
    """Set the homepage title and description (empty: the storefront's);
    commits."""
    row = (await session.exec(select(HomepageSeo))).first()
    values = {"title": body.title.strip(), "description": body.description.strip()}
    try:
        translations = clean_translations(
            body.translations,
            previous=row.translations if row else None,
            source_values=values,
            fields=HOMEPAGE_SEO_FIELDS,
        )
    except InvalidTranslations as exc:
        raise _invalid(exc) from exc
    if row is None:
        row = HomepageSeo()
    row.title = values["title"]
    row.description = values["description"]
    row.translations = translations
    row.modify_at = utcnow()
    row.modify_by_id = actor_id
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


async def update_seo_texts(
    session: AsyncSession,
    row: HomepageSeo,
    actor_id: uuid.UUID | None,
    values: dict[str, Any] | None = None,
    *,
    translations: dict[str, dict[str, Any]] | None = None,
) -> HomepageSeo:
    """Write the title and / or description and / or their translations,
    the rest as stored, through :func:`save_seo`."""
    body = HomepageSeoWrite(
        title=row.title or "",
        description=row.description or "",
        translations=dict(row.translations or {}),
    )
    for field, value in (values or {}).items():
        if field not in HOMEPAGE_SEO_FIELDS:
            raise ValueError(f"not a homepage SEO field: {field}")
        setattr(body, field, value)
    if translations is not None:
        body.translations = translations
    return await save_seo(session, body, actor_id)


__all__ = [
    "HOMEPAGE_BLOCK_TEXT_FIELDS",
    "save_seo",
    "update_block_texts",
    "update_seo_texts",
    "with_translations",
    "write_of",
]
