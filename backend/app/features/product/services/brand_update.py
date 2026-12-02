"""Writing the texts of a brand sheet and of its « Notre sélection » lines.

The admin's full save (``PUT /admin/brands/{id}``) and the acceptance of an
AI draft go through the same field rules: text stripped (empty → ``None``),
the long text cleaned by :func:`clean_html`. Only the fields given are
written: accepting the summary leaves the long text, the quote block and the
translations as they are (a translation whose source changed shows « à
revoir » by its digest, as after a manual edit).
"""

from __future__ import annotations

from collections.abc import Mapping

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.html_clean import clean_html
from app.features.product.models.brand import Brand, BrandHighlight

#: The text columns of a brand sheet, in display order.
BRAND_TEXT_FIELDS: tuple[str, ...] = (
    "description",
    "long_description",
    "quote_title",
    "quote_text",
)
#: The text columns of a « Notre sélection » line.
HIGHLIGHT_TEXT_FIELDS: tuple[str, ...] = ("label", "pitch")


def clean_brand_text(field: str, value: str | None) -> str | None:
    """A brand text as stored: stripped, the long text cleaned, empty → None."""
    text = (value or "").strip()
    if field == "long_description":
        text = (clean_html(text) or "").strip()
    return text or None


def clean_highlight_text(value: str | None) -> str | None:
    return (value or "").strip() or None


def set_brand_texts(brand: Brand, values: Mapping[str, str | None]) -> list[str]:
    """Write the given text fields on ``brand`` (no commit). Returns the
    fields written; an unknown field is a programming error."""
    written: list[str] = []
    for field, value in values.items():
        if field not in BRAND_TEXT_FIELDS:
            raise ValueError(f"not a brand text field: {field}")
        setattr(brand, field, clean_brand_text(field, value))
        written.append(field)
    return written


def set_highlight_texts(
    highlight: BrandHighlight, values: Mapping[str, str | None]
) -> list[str]:
    """Write the given fields of one « Notre sélection » line (no commit)."""
    written: list[str] = []
    for field, value in values.items():
        if field not in HIGHLIGHT_TEXT_FIELDS:
            raise ValueError(f"not a highlight text field: {field}")
        setattr(highlight, field, clean_highlight_text(value))
        written.append(field)
    return written


async def update_brand_texts(
    session: AsyncSession, brand: Brand, values: Mapping[str, str | None]
) -> Brand:
    """Write some text fields of a brand sheet, the others untouched; commits."""
    set_brand_texts(brand, values)
    session.add(brand)
    await session.commit()
    await session.refresh(brand)
    return brand


async def update_highlight_texts(
    session: AsyncSession,
    highlight: BrandHighlight,
    values: Mapping[str, str | None],
) -> BrandHighlight:
    """Write the label and / or pitch of one « Notre sélection » line, its
    place and translations untouched; commits."""
    set_highlight_texts(highlight, values)
    session.add(highlight)
    await session.commit()
    await session.refresh(highlight)
    return highlight


__all__ = [
    "BRAND_TEXT_FIELDS",
    "HIGHLIGHT_TEXT_FIELDS",
    "clean_brand_text",
    "clean_highlight_text",
    "set_brand_texts",
    "set_highlight_texts",
    "update_brand_texts",
    "update_highlight_texts",
]
