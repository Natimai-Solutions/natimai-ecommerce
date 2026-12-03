"""Saving an editable page (``PUT /admin/pages/{slug}``).

The admin's upsert and the acceptance of an AI draft (lot 6: the title, the
body, their translations) go through :func:`upsert_content_page`: the body
cleaned by ``clean_html``, the translations cleaned by
``clean_html_translations`` and stamped against the French they translate.
An AI accept rebuilds the payload from the stored page (:func:`write_of`)
and changes the accepted texts only.
"""

from __future__ import annotations

from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import (
    CONTENT_PAGE_FIELDS,
    InvalidTranslations,
    clean_translations,
)
from app.core.errors import AppError
from app.core.html_clean import clean_html, clean_html_translations
from app.features.content.crud import crud_content_page
from app.features.content.models import (
    ContentPage,
    ContentPageCreate,
    ContentPageWrite,
)

#: The text columns of a page an AI draft may write.
CONTENT_PAGE_TEXT_FIELDS: tuple[str, ...] = CONTENT_PAGE_FIELDS


def bad_translations(exc: InvalidTranslations) -> AppError:
    return AppError(
        code="content.translations.invalid",
        status_code=400,
        message="Invalid translations.",
        details={"problem": str(exc)},
    )


async def upsert_content_page(
    session: AsyncSession,
    slug: str,
    body: ContentPageWrite,
    user: Any,
    *,
    existing: ContentPage | None = None,
) -> ContentPage:
    """Create or replace the page ``slug`` (its slug checked by the
    caller); commits."""
    if existing is None:
        existing = await crud_content_page.get_by_slug(session, slug)
    data = body.model_dump()
    data["body_html"] = clean_html(data["body_html"])
    try:
        data["translations"] = clean_translations(
            clean_html_translations(body.translations, ("body_html",)),
            # Cleaned too: cleaning a legacy text alone is not an edit, so it
            # never marks a stale translation as up to date.
            previous=clean_html_translations(
                existing.translations if existing is not None else None,
                ("body_html",),
            ),
            source_values=data,
            fields=CONTENT_PAGE_FIELDS,
        )
    except InvalidTranslations as exc:
        raise bad_translations(exc) from exc
    if existing is None:
        return await crud_content_page.create(
            session, data=ContentPageCreate(slug=slug, **data), user=user
        )
    return await crud_content_page.update(
        session, id=existing.id, data=data, user=user, record=existing
    )


def write_of(page: ContentPage) -> ContentPageWrite:
    """The payload that saves ``page`` as it is stored."""
    return ContentPageWrite(
        title=page.title,
        body_html=page.body_html or "",
        is_published=page.is_published,
        translations=dict(page.translations or {}),
    )


async def update_page_texts(
    session: AsyncSession,
    page: ContentPage,
    user: Any,
    values: dict[str, Any] | None = None,
    *,
    translations: dict[str, dict[str, Any]] | None = None,
) -> ContentPage:
    """Write some texts of a page and / or its translations, the rest as
    stored, through :func:`upsert_content_page`. Commits."""
    body = write_of(page)
    for field, value in (values or {}).items():
        if field not in CONTENT_PAGE_TEXT_FIELDS:
            raise ValueError(f"not a page text field: {field}")
        setattr(body, field, value)
    if translations is not None:
        body.translations = translations
    return await upsert_content_page(session, page.slug, body, user, existing=page)


__all__ = [
    "CONTENT_PAGE_TEXT_FIELDS",
    "bad_translations",
    "update_page_texts",
    "upsert_content_page",
    "write_of",
]
