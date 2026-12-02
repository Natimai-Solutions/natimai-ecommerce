"""Translated content (R9 / T3): validation, staleness and overlay."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core import i18n
from app.core.content_i18n import (
    KEEP_SOURCE_KEY,
    PRODUCT_FIELDS,
    PRODUCT_SEO_FIELDS,
    REFRESH_KEY,
    InvalidTranslations,
    clean_translations,
    localize,
    source_digest,
    translation_status,
)

SOURCE = {"name": "Souris", "description": "Sans fil", "long_description": None}


def test_clean_drops_blank_fields_unknown_fields_and_the_default_language() -> None:
    cleaned = clean_translations(
        {
            "en": {"name": " Mouse ", "description": "", "price": "12", "x": 1},
            "fr": {"name": "ignoré"},
            "EN-GB": {"long_description": "<p>Wireless</p>"},
        },
        previous=None,
        source_values=SOURCE,
        fields=PRODUCT_FIELDS,
    )
    # en-GB normalises to en and the two entries merge on the last one seen.
    assert set(cleaned) == {"en"}
    assert cleaned["en"]["long_description"] == "<p>Wireless</p>"
    assert "price" not in cleaned["en"]
    assert cleaned["en"]["_source"] == source_digest(SOURCE, PRODUCT_FIELDS)

    assert (
        clean_translations(
            {"en": {"name": "  "}},
            previous=None,
            source_values=SOURCE,
            fields=PRODUCT_FIELDS,
        )
        == {}
    )
    with pytest.raises(InvalidTranslations):
        clean_translations(
            {"es": {"name": "Ratón"}},
            previous=None,
            source_values=SOURCE,
            fields=PRODUCT_FIELDS,
        )


def test_a_translation_goes_stale_when_the_source_changes_until_reviewed() -> None:
    first = clean_translations(
        {"en": {"name": "Mouse"}},
        previous=None,
        source_values=SOURCE,
        fields=PRODUCT_FIELDS,
    )
    assert translation_status(first, SOURCE, PRODUCT_FIELDS, locales=["fr", "en"]) == {
        "en": "ok"
    }

    edited = {**SOURCE, "name": "Souris ergonomique"}
    assert translation_status(first, edited, PRODUCT_FIELDS, locales=["en"]) == {
        "en": "stale"
    }

    # Saving the form again with the same English text keeps the old digest…
    resent = clean_translations(
        first, previous=first, source_values=edited, fields=PRODUCT_FIELDS
    )
    assert resent["en"]["_source"] == first["en"]["_source"]
    assert translation_status(resent, edited, PRODUCT_FIELDS, locales=["en"]) == {
        "en": "stale"
    }
    # …a changed text, or an explicit review, refreshes it.
    retranslated = clean_translations(
        {"en": {"name": "Ergonomic mouse"}},
        previous=first,
        source_values=edited,
        fields=PRODUCT_FIELDS,
    )
    assert translation_status(retranslated, edited, PRODUCT_FIELDS, locales=["en"]) == {
        "en": "ok"
    }
    reviewed = clean_translations(
        {"en": {"name": "Mouse", "_refresh": True}},
        previous=first,
        source_values=edited,
        fields=PRODUCT_FIELDS,
    )
    assert translation_status(reviewed, edited, PRODUCT_FIELDS, locales=["en"]) == {
        "en": "ok"
    }
    assert translation_status({}, edited, PRODUCT_FIELDS, locales=["en"]) == {
        "en": "missing"
    }


def test_localize_overlays_the_request_language_and_keeps_the_source_elsewhere() -> (
    None
):
    public = SimpleNamespace(
        name="Souris",
        description="Sans fil",
        long_description=None,
        translations={"en": {"name": "Mouse", "_source": "x"}},
    )
    localize(public, PRODUCT_FIELDS, lang="en")
    assert (public.name, public.description) == ("Mouse", "Sans fil")

    token = i18n.set_request_locale("fr")
    try:
        again = SimpleNamespace(name="Souris", translations={"en": {"name": "Mouse"}})
        localize(again, PRODUCT_FIELDS)
        assert again.name == "Souris"
    finally:
        i18n.reset_request_locale(token)


def test_seo_texts_never_fall_back_on_the_default_language() -> None:
    """An English page without English SEO texts gets none (the storefront
    then uses the translated name and summary), never the French ones."""
    public = SimpleNamespace(
        name="Souris",
        description="Sans fil",
        seo_title="Souris sans fil pas chère",
        seo_description="Une souris sans fil.",
        translations={"en": {"name": "Mouse", "seo_title": "Wireless mouse"}},
    )
    localize(public, PRODUCT_FIELDS, lang="en", own_only=PRODUCT_SEO_FIELDS)
    assert (public.name, public.seo_title, public.seo_description) == (
        "Mouse",
        "Wireless mouse",
        None,
    )
    # The default language keeps its own SEO texts.
    french = SimpleNamespace(
        seo_title="Souris", seo_description="Sans fil", translations={}
    )
    localize(french, PRODUCT_FIELDS, lang="fr", own_only=PRODUCT_SEO_FIELDS)
    assert (french.seo_title, french.seo_description) == ("Souris", "Sans fil")


def test_keep_source_leaves_a_partly_reviewed_translation_stale() -> None:
    digest = source_digest(SOURCE, PRODUCT_FIELDS)
    previous = {"en": {"name": "Mouse", "description": "Old", "_source": "0ld"}}
    incoming = {"en": {"name": "Wireless mouse", "description": "Old"}}

    kept = clean_translations(
        {"en": {**incoming["en"], KEEP_SOURCE_KEY: True, REFRESH_KEY: True}},
        previous=previous,
        source_values=SOURCE,
        fields=PRODUCT_FIELDS,
    )
    assert kept["en"]["_source"] == "0ld"
    assert translation_status(kept, SOURCE, PRODUCT_FIELDS, locales=["en"]) == {
        "en": "stale"
    }
    # No previous stamp: still stale, never « up to date ».
    first = clean_translations(
        {"en": {"name": "Mouse", KEEP_SOURCE_KEY: True}},
        previous=None,
        source_values=SOURCE,
        fields=PRODUCT_FIELDS,
    )
    assert first["en"]["_source"] != digest
    # Without the flag a text edit refreshes the stamp, as before.
    edited = clean_translations(
        incoming, previous=previous, source_values=SOURCE, fields=PRODUCT_FIELDS
    )
    assert edited["en"]["_source"] == digest
