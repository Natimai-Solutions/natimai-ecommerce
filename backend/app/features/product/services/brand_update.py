"""Writing the texts of a brand sheet and of its « Notre sélection » lines.

The admin's full save (``PUT /admin/brands/{id}``) and the acceptance of an
AI draft go through the same field rules: text stripped (empty → ``None``),
the long text cleaned by :func:`clean_html`. Only the fields given are
written: accepting the summary leaves the long text, the quote block and the
translations as they are (a translation whose source changed shows « à
revoir » by its digest, as after a manual edit).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import (
    BRAND_FIELDS,
    BRAND_HIGHLIGHT_FIELDS,
    clean_translations,
)
from app.core.errors import AppError
from app.core.html_clean import clean_html, clean_html_translations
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


def set_brand_translations(brand: Brand, incoming: Mapping[str, Any] | None) -> None:
    """Validate, clean (HTML of the long text) and stamp the translations of
    a brand sheet against its current texts (no commit). Raises
    ``InvalidTranslations`` for a language the shop does not know."""
    brand.translations = clean_translations(
        clean_html_translations(incoming, ("long_description",)),
        # Cleaned too: cleaning a legacy text alone is not an edit, so it
        # never marks a stale translation as up to date.
        previous=clean_html_translations(brand.translations, ("long_description",)),
        source_values={field: getattr(brand, field) for field in BRAND_FIELDS},
        fields=BRAND_FIELDS,
    )


def highlight_translations(
    incoming: Mapping[str, Any] | None,
    *,
    previous: Mapping[str, Any] | None,
    label: str | None,
    pitch: str | None,
) -> dict[str, Any]:
    """The stamped translations of a « Notre sélection » line."""
    return clean_translations(
        incoming,
        previous=previous,
        source_values={"label": label, "pitch": pitch},
        fields=BRAND_HIGHLIGHT_FIELDS,
    )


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
    "highlight_translations",
    "set_brand_translations",
    "set_brand_texts",
    "set_highlight_texts",
    "update_brand_texts",
    "update_highlight_texts",
]


#: One label of a host name (letters, digits, inner hyphens).
_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def website_url(value: str | None) -> str | None:
    """The brand's official website as stored: ``https://host[/path]``.

    Empty → ``None``. A missing scheme means https. Only http(s), a public
    ASCII host name (labels of letters, digits and hyphens, a dot, a
    non-numeric top level: no IP address, no ``localhost``), no credentials
    and no port: the AI drafting gives this host to the web tools as their
    only allowed domain. The query and the fragment are dropped. Anything
    else is a 422 ``brand.website_invalid``.
    """
    text = (value or "").strip()
    if not text:
        return None
    if "://" not in text:
        text = f"https://{text}"
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        parts, port = None, None
    host = (parts.hostname or "").lower() if parts is not None else ""
    labels = host.split(".")
    if (
        parts is None
        or parts.scheme not in {"http", "https"}
        or len(labels) < 2
        or not all(_HOST_LABEL.match(label) for label in labels)
        or labels[-1].isdigit()
        or parts.username
        or parts.password
        or port is not None
        or len(text) > 300
    ):
        raise AppError(
            code="brand.website_invalid",
            status_code=422,
            message="Invalid website address.",
            details={"field": "website_url"},
        )
    path = parts.path.rstrip("/")
    return f"{parts.scheme}://{host}{path}"


def website_domain(url: str | None) -> str | None:
    """The domain the web tools may read for ``url`` (``www.`` dropped, so
    the brand's other subdomains are allowed too)."""
    if not url:
        return None
    host = (urlsplit(url).hostname or "").lower()
    if host.startswith("www.") and not _public_suffix(host[4:]):
        host = host[4:]
    return host or None


#: Second-level labels registries sell names under (``co.uk``, ``com.au``…).
_SECOND_LEVEL = frozenset({"ac", "co", "com", "edu", "gov", "net", "org", "ne", "or"})


def _public_suffix(host: str) -> bool:
    """``host`` is a top-level domain or a registry's second level
    (``com``, ``co.uk``): ``www.`` is part of the site's name there, else the
    tools would read every site under that suffix."""
    labels = host.split(".")
    return len(labels) < 2 or (
        len(labels) == 2 and labels[0] in _SECOND_LEVEL and len(labels[1]) == 2
    )
