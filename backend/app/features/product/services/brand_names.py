"""Brand names: the comparable key of a manufacturer name, and the brand a
catalogue manufacturer filter (``?mfr=``) stands for (lot BR).

Kept apart from ``brands`` (which reads the catalogue through
``crud_product``) so the product search can resolve a filter without an
import cycle.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from sqlalchemy import func, literal_column
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.features.product.models.brand import Brand, BrandAlias

#: Company forms that do not tell brands apart.
_SUFFIXES = (
    "incorporated",
    "corporation",
    "company",
    "limited",
    "gmbh",
    "inc",
    "corp",
    "ltd",
    "llc",
    "co",
    "sa",
    "sas",
    "sarl",
    "ag",
    "bv",
    "plc",
    "srl",
    "spa",
)


def brand_key(name: str | None) -> str:
    """The comparable form of a brand name ('' for nothing usable)."""
    text = (
        unicodedata.normalize("NFKD", (name or "").strip())
        .encode("ascii", "ignore")
        .decode()
    )
    words = re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()
    return " ".join(words)[:100]


def brand_key_sql(text: Any) -> Any:
    """SQL: ``brand_key`` of a text column, word for word (the facet and the
    manufacturer filter group the supplier's spellings by it, as the link to
    the sheet does): NFKD, non-ASCII dropped, lower case, non-alphanumerics
    as one space, trailing company forms dropped but the first word."""
    ascii_text = func.regexp_replace(
        func.normalize(func.coalesce(text, ""), literal_column("NFKD")),
        "[^\\x01-\\x7f]",
        "",
        "g",
    )
    words = func.btrim(
        func.regexp_replace(func.lower(ascii_text), "[^a-z0-9]+", " ", "g")
    )
    suffixes = "|".join(_SUFFIXES)
    return func.left(func.regexp_replace(words, f"( ({suffixes}))+$", ""), 100)


def listed_brand_conditions() -> tuple[Any, ...]:
    """SQL: a sheet the storefront shows (facet, filter): validated, active."""
    return (col(Brand.is_validated).is_(True), col(Brand.is_active).is_(True))


async def listed_brand_for_name(
    session: AsyncSession, name: str | None
) -> Brand | None:
    """The shown brand a manufacturer name stands for, else None.

    The facet's own name first (case aside), then any other spelling of the
    sheet: an alias (« HP Inc. », « Hewlett-Packard ») or the same key. A
    spelling whose sheet is to validate or hidden stands for none: the
    storefront shows those products under their supplier's text.

    Public and anonymous (every catalogue search with a manufacturer): at
    most three small queries, whatever the number of sheets; never the sheets
    « to validate » that supplier imports keep adding (only the alias key and
    the shown sheets are read).
    """
    clean = (name or "").strip()
    key = brand_key(clean)
    if not clean or not key:
        return None
    listed = listed_brand_conditions()
    brand = (
        await session.exec(
            select(Brand)
            .where(*listed, func.lower(col(Brand.name)) == clean.lower())
            .order_by(col(Brand.name), col(Brand.id))
        )
    ).first()
    if brand is not None:
        return brand
    alias = (
        await session.exec(select(BrandAlias).where(col(BrandAlias.key) == key))
    ).first()
    if alias is not None:
        # The spelling belongs to that sheet, shown or not (the supplier
        # imports link it there): no other sheet takes it.
        found = await session.get(Brand, alias.brand_id)
        if found is None or not (found.is_validated and found.is_active):
            return None
        return found
    same_key = next(
        (
            brand_id
            for brand_id, brand_name in (
                await session.exec(
                    select(Brand.id, Brand.name)
                    .where(*listed)
                    .order_by(col(Brand.name), col(Brand.id))
                )
            ).all()
            if brand_key(brand_name) == key
        ),
        None,
    )
    return await session.get(Brand, same_key) if same_key is not None else None


__all__ = [
    "brand_key",
    "brand_key_sql",
    "listed_brand_conditions",
    "listed_brand_for_name",
]
