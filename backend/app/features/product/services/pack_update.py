"""Saving a configuration (« pack ») and its components.

The admin's full save (``POST /admin/packs``, ``PUT /admin/packs/{id}``) and
the acceptance of an AI draft (lot 6: the pack's texts, a component's note,
their translations) go through :func:`save_pack`: the same cleaning
(``clean_html`` on the long text, ``clean_translations`` stamping each
language against the French it translates). An AI accept rebuilds the
configuration's payload from what is stored (:func:`write_of`), changes the
accepted texts only, and saves it the same way.

The components are updated in place, by product: a component kept from one
save to the next keeps its row (its id is what an AI draft on its note
refers to).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import (
    PACK_FIELDS,
    PACK_ITEM_FIELDS,
    InvalidTranslations,
    clean_translations,
)
from app.core.datetimes import utcnow
from app.core.errors import AppError
from app.core.html_clean import clean_html, clean_html_translations
from app.features.product.models.pack import Pack, PackItem
from app.features.product.services.packs import pack_items

#: The text columns of a configuration, in display order.
PACK_TEXT_FIELDS: tuple[str, ...] = PACK_FIELDS
#: The text column of a component.
PACK_ITEM_TEXT_FIELDS: tuple[str, ...] = PACK_ITEM_FIELDS


class PackItemWrite(BaseModel):
    product_id: uuid.UUID
    quantity: int = Field(default=1, ge=1, le=999)
    is_optional: bool = False
    note: str | None = Field(default=None, max_length=160)
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)


class PackWrite(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str | None = Field(default=None, max_length=120)
    summary: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=20000)
    media_id: uuid.UUID | None = None
    brand_id: uuid.UUID | None = None
    is_published: bool = False
    position: int = Field(default=0, ge=0, le=9999)
    #: D2: taken off the required components when the cart holds them all.
    discount_pct: Decimal = Field(default=Decimal("0"), ge=0, le=50, decimal_places=2)
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)
    items: list[PackItemWrite] = Field(default_factory=list, max_length=40)


def clean_pack_translations(
    incoming: dict[str, dict[str, Any]] | None,
    previous: dict[str, dict[str, Any]] | None,
    source: dict[str, Any],
    fields: tuple[str, ...],
) -> dict[str, dict[str, Any]]:
    """Validated and stamped translations (400 ``pack.translations``)."""
    try:
        return clean_translations(
            incoming or {}, previous=previous, source_values=source, fields=fields
        )
    except InvalidTranslations as exc:
        raise AppError(
            code="pack.translations",
            status_code=400,
            message="Invalid translations.",
            details={"field": "translations", "problem": str(exc)},
        ) from exc


async def save_pack(
    session: AsyncSession, pack: Pack, body: PackWrite, slug: str
) -> uuid.UUID:
    """Write ``body`` on ``pack`` and its components; commits. The payload
    is checked by the caller (the route's ``_check``)."""
    pack.name = body.name.strip()
    pack.slug = slug
    pack.summary = (body.summary or "").strip() or None
    pack.description = clean_html((body.description or "").strip()) or None
    pack.media_id = body.media_id
    pack.brand_id = body.brand_id
    pack.is_published = body.is_published
    pack.position = body.position
    pack.discount_pct = body.discount_pct
    pack.modify_at = utcnow()
    pack.translations = clean_pack_translations(
        clean_html_translations(body.translations, ("description",)),
        # Cleaned too: cleaning a legacy text alone is not an edit, so it never
        # marks a stale translation as up to date.
        clean_html_translations(pack.translations, ("description",)),
        {"name": pack.name, "summary": pack.summary, "description": pack.description},
        PACK_FIELDS,
    )
    session.add(pack)
    await session.flush()
    previous = {i.product_id: i for i in await pack_items(session, pack.id)}
    wanted = {item.product_id for item in body.items}
    for product_id, row in previous.items():
        if product_id not in wanted:
            await session.delete(row)
    await session.flush()
    for position, item in enumerate(body.items):
        note = (item.note or "").strip() or None
        before = previous.get(item.product_id)
        translations = clean_pack_translations(
            item.translations,
            before.translations if before else None,
            {"note": note},
            PACK_ITEM_FIELDS,
        )
        row = before or PackItem(pack_id=pack.id, product_id=item.product_id)
        row.quantity = item.quantity
        row.position = position
        row.is_optional = item.is_optional
        row.note = note
        row.translations = translations
        session.add(row)
    pack_id = pack.id
    await session.commit()
    return pack_id


async def write_of(session: AsyncSession, pack: Pack) -> PackWrite:
    """The payload that saves ``pack`` as it is stored (an AI accept changes
    some texts of it and saves it through :func:`save_pack`)."""
    items = await pack_items(session, pack.id)
    return PackWrite(
        name=pack.name,
        slug=pack.slug,
        summary=pack.summary,
        description=pack.description,
        media_id=pack.media_id,
        brand_id=pack.brand_id,
        is_published=pack.is_published,
        position=pack.position,
        discount_pct=Decimal(str(pack.discount_pct or 0)),
        translations=dict(pack.translations or {}),
        items=[
            PackItemWrite(
                product_id=i.product_id,
                quantity=i.quantity,
                is_optional=i.is_optional,
                note=i.note,
                translations=dict(i.translations or {}),
            )
            for i in items
        ],
    )


async def update_pack_texts(
    session: AsyncSession,
    pack: Pack,
    values: dict[str, Any] | None = None,
    *,
    translations: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Write some texts of a configuration (``values``, columns of
    :data:`PACK_TEXT_FIELDS`) and / or its translations, the rest as stored,
    through :func:`save_pack`. Commits."""
    body = await write_of(session, pack)
    for field, value in (values or {}).items():
        if field not in PACK_TEXT_FIELDS:
            raise ValueError(f"not a pack text field: {field}")
        setattr(body, field, value)
    if translations is not None:
        body.translations = translations
    await save_pack(session, pack, body, pack.slug)


async def update_pack_item_texts(
    session: AsyncSession,
    item: PackItem,
    values: dict[str, Any] | None = None,
    *,
    translations: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Write a component's note and / or its translations, the configuration
    as stored, through :func:`save_pack`. Commits."""
    pack = await session.get(Pack, item.pack_id)
    if pack is None:
        raise LookupError("pack item without its pack")
    body = await write_of(session, pack)
    for line in body.items:
        if line.product_id != item.product_id:
            continue
        for field, value in (values or {}).items():
            if field not in PACK_ITEM_TEXT_FIELDS:
                raise ValueError(f"not a pack item text field: {field}")
            setattr(line, field, value)
        if translations is not None:
            line.translations = translations
    await save_pack(session, pack, body, pack.slug)


__all__ = [
    "PACK_ITEM_TEXT_FIELDS",
    "PACK_TEXT_FIELDS",
    "PackItemWrite",
    "PackWrite",
    "clean_pack_translations",
    "save_pack",
    "update_pack_item_texts",
    "update_pack_texts",
    "write_of",
]
