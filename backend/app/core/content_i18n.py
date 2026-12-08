"""Translated content (R9 / T3): one JSONB column per translatable entity.

Products, categories, pages, homepage blocks and spec definitions keep their
columns in the shop's default language (what the supplier sync and Icecat
write) and carry a ``translations`` column of the form::

    {"en": {"name": "...", "long_description": "...", "_source": "9f2c…"}}

``_source`` is a digest of the default-language texts at the time the
translation was saved (Shopify keeps the same kind of fingerprint): when the
source text changes afterwards, the translation reads as *stale* in the
back-office until someone looks at it again.

The public API resolves the language of the request (``Accept-Language``,
see :mod:`app.core.i18n`) and overlays the translation on the public schema,
field by field, falling back to the default language for anything missing.
The back-office always reads and writes the source language plus the raw
``translations`` mapping.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from app.core.i18n import (
    SUPPORTED_LOCALES,
    default_locale,
    normalize_locale,
    offered_locales,
    request_locale,
)

Translations = dict[str, dict[str, Any]]

#: Metadata key inside a language entry: digest of the source texts.
SOURCE_KEY = "_source"
#: Sent by the back-office to mark a translation as reviewed (fresh digest)
#: without changing its text.
REFRESH_KEY = "_refresh"
#: Set by a partial review (some fields of the language were not reviewed):
#: the entry keeps its previous ``_source`` even though its texts changed,
#: so a translation that was stale stays stale. Wins over ``_refresh``.
KEEP_SOURCE_KEY = "_keep_source"

#: Product fields never shown in the default language on a page in another
#: one: without their own translation the storefront uses the translated
#: name and summary instead.
PRODUCT_SEO_FIELDS: tuple[str, ...] = ("seo_title", "seo_description")

#: Translatable fields per entity (the column names of the default language).
#: Appending a field changes every product's source digest: the migration
#: that adds one re-stamps the translations that were up to date (see
#: ``c1a9e7f3b5d2_ai_writing``).
PRODUCT_FIELDS: tuple[str, ...] = (
    "name",
    "description",
    "long_description",
    "seo_title",
    "seo_description",
    "features",
)
#: Translatable fields whose value is a list of texts (one per line): the
#: highlights. Their translation is a list too; the digest joins the items
#: (see ``e7b3c9d1f5a2_translated_features``).
PRODUCT_LIST_FIELDS: tuple[str, ...] = ("features",)
#: Every list field, whatever the entity (a field name means the same kind
#: of value everywhere).
LIST_FIELDS: frozenset[str] = frozenset(PRODUCT_LIST_FIELDS)
#: Separator of the items of a list field inside the digest.
_ITEM_SEPARATOR = "\x1e"
CATEGORY_FIELDS: tuple[str, ...] = ("display_name", "description")
#: A brand sheet's translated text (lot BR).
BRAND_FIELDS: tuple[str, ...] = (
    "description",
    "long_description",
    "quote_title",
    "quote_text",
)
BRAND_HIGHLIGHT_FIELDS: tuple[str, ...] = ("label", "pitch")
PACK_FIELDS: tuple[str, ...] = ("name", "summary", "description")
PACK_ITEM_FIELDS: tuple[str, ...] = ("note",)
CONTENT_PAGE_FIELDS: tuple[str, ...] = ("title", "body_html")
#: A blog article (« Conseils ») and the label of a product it cites.
BLOG_POST_FIELDS: tuple[str, ...] = (
    "title",
    "excerpt",
    "body_html",
    "seo_title",
    "seo_description",
)
BLOG_POST_PRODUCT_FIELDS: tuple[str, ...] = ("label",)
HOMEPAGE_BLOCK_FIELDS: tuple[str, ...] = (
    "title",
    "subtitle",
    "cta_label",
    "alt",
    "body_html",
)
#: A media library image: its alternative text (lot 6, step 3).
MEDIA_ASSET_FIELDS: tuple[str, ...] = ("alt",)
#: ``label_fr`` is the column of the default-language label (historical name).
SPEC_DEFINITION_FIELDS: tuple[str, ...] = ("label_fr",)
#: A variant option (« Couleur ») and one of its values (« Noir »): the
#: column holds the canonical text the variants store.
VARIANT_OPTION_FIELDS: tuple[str, ...] = ("name",)
VARIANT_OPTION_VALUE_FIELDS: tuple[str, ...] = ("value",)


class InvalidTranslations(ValueError):
    """The back-office sent a language the shop does not know."""


def list_items(value: Any) -> list[str]:
    """The non-blank items of a list field (a text counts one item per
    line), stripped, in order."""
    if value is None:
        return []
    raw = value.splitlines() if isinstance(value, str) else value
    if not isinstance(raw, list | tuple):
        return []
    return [str(item).strip() for item in raw if str(item or "").strip()]


def _digest_text(field: str, value: Any) -> str:
    if field in LIST_FIELDS:
        return _ITEM_SEPARATOR.join(list_items(value))
    return str(value or "").strip()


def source_digest(values: Mapping[str, Any], fields: Sequence[str]) -> str:
    """Fingerprint of the default-language texts (order of ``fields``; the
    items of a list field joined)."""
    joined = "\x1f".join(_digest_text(field, values.get(field)) for field in fields)
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:16]  # noqa: S324


def _texts(entry: Mapping[str, Any], fields: Sequence[str]) -> dict[str, Any]:
    """The non-blank translated texts of one language entry (a list of
    non-blank items for a list field)."""
    out: dict[str, Any] = {}
    for field in fields:
        value = entry.get(field)
        if field in LIST_FIELDS:
            items = list_items(value)
            if items:
                out[field] = items
        elif isinstance(value, str) and value.strip():
            out[field] = value.strip()
    return out


def clean_translations(
    incoming: Mapping[str, Any] | None,
    *,
    previous: Mapping[str, Any] | None,
    source_values: Mapping[str, Any],
    fields: Sequence[str],
) -> Translations:
    """Validate and stamp what the back-office sent.

    * a language outside :data:`SUPPORTED_LOCALES` is refused
      (:class:`InvalidTranslations`); the default language is ignored (its
      texts live in the columns);
    * unknown fields and blank texts are dropped; a language without any text
      disappears;
    * ``_source`` is kept from ``previous`` when the texts did not change, so
      a save that only touched the source language still shows the
      translation as stale; it is refreshed when the texts changed or when
      the entry carries ``_refresh``;
    * an entry carrying ``_keep_source`` keeps the ``_source`` of
      ``previous`` (an empty one, so « stale », when there was none): only
      part of it was reviewed.
    """
    if not incoming:
        return {}
    previous = previous or {}
    default = default_locale()
    digest = source_digest(source_values, fields)
    out: Translations = {}
    for raw_lang, entry in incoming.items():
        lang = normalize_locale(raw_lang)
        if lang is None:
            raise InvalidTranslations(
                f"langue inconnue : {raw_lang!r} (attendu : "
                f"{', '.join(SUPPORTED_LOCALES)})"
            )
        if lang == default or not isinstance(entry, Mapping):
            continue
        texts = _texts(entry, fields)
        if not texts:
            continue
        before = previous.get(lang) or {}
        unchanged = _texts(before, fields) == texts and SOURCE_KEY in before
        if entry.get(KEEP_SOURCE_KEY):
            stamp = str(before.get(SOURCE_KEY) or "")
        elif entry.get(REFRESH_KEY) or not unchanged:
            stamp = digest
        else:
            stamp = before[SOURCE_KEY]
        out[lang] = {**texts, SOURCE_KEY: stamp}
    return out


def translation_status(
    translations: Mapping[str, Any] | None,
    source_values: Mapping[str, Any],
    fields: Sequence[str],
    *,
    locales: Iterable[str] | None = None,
) -> dict[str, str]:
    """``{"en": "ok" | "stale" | "missing"}`` for every offered language
    other than the default (what the back-office shows next to the tabs)."""
    translations = translations or {}
    default = default_locale()
    digest = source_digest(source_values, fields)
    status: dict[str, str] = {}
    for lang in locales if locales is not None else offered_locales():
        if lang == default:
            continue
        entry = translations.get(lang) or {}
        if not _texts(entry, fields):
            status[lang] = "missing"
        elif entry.get(SOURCE_KEY) != digest:
            status[lang] = "stale"
        else:
            status[lang] = "ok"
    return status


def translated_values(
    translations: Mapping[str, Any] | None, fields: Sequence[str], lang: str
) -> dict[str, Any]:
    """The texts of ``lang`` (non-blank only), empty for the default language."""
    if not translations or lang == default_locale():
        return {}
    return _texts(translations.get(lang) or {}, fields)


def localize(
    obj: Any,
    fields: Sequence[str],
    *,
    lang: str | None = None,
    own_only: Sequence[str] = (),
) -> Any:
    """Overlay the translation of ``lang`` (default: the request's language)
    on a public schema instance, field by field; the source text stays for a
    field without translation, except for the ``own_only`` fields (SEO
    texts: a page in English never gets a French ``<title>``), which become
    ``None`` so the storefront falls back on its translated texts. Returns
    ``obj``."""
    code = lang or request_locale()
    values = translated_values(getattr(obj, "translations", None), fields, code)
    for field, value in values.items():
        setattr(obj, field, value)
    if code != default_locale():
        for field in own_only:
            if field not in values:
                setattr(obj, field, None)
    return obj


def localize_all(
    items: Iterable[Any], fields: Sequence[str], *, own_only: Sequence[str] = ()
) -> None:
    """:func:`localize` every item for the request's language (one lookup)."""
    code = request_locale()
    if code == default_locale():
        return
    for item in items:
        localize(item, fields, lang=code, own_only=own_only)


__all__ = [
    "BLOG_POST_FIELDS",
    "BLOG_POST_PRODUCT_FIELDS",
    "BRAND_FIELDS",
    "BRAND_HIGHLIGHT_FIELDS",
    "CATEGORY_FIELDS",
    "CONTENT_PAGE_FIELDS",
    "PACK_FIELDS",
    "PACK_ITEM_FIELDS",
    "HOMEPAGE_BLOCK_FIELDS",
    "LIST_FIELDS",
    "MEDIA_ASSET_FIELDS",
    "PRODUCT_FIELDS",
    "PRODUCT_LIST_FIELDS",
    "PRODUCT_SEO_FIELDS",
    "KEEP_SOURCE_KEY",
    "REFRESH_KEY",
    "SOURCE_KEY",
    "SPEC_DEFINITION_FIELDS",
    "VARIANT_OPTION_FIELDS",
    "VARIANT_OPTION_VALUE_FIELDS",
    "InvalidTranslations",
    "Translations",
    "clean_translations",
    "localize",
    "list_items",
    "localize_all",
    "source_digest",
    "translated_values",
    "translation_status",
]
