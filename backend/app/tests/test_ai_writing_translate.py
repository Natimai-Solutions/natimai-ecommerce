"""AI writing, lot 4 (translations fr → en), without a database.

The digest of a list field (``features``), the checks of a translated text
against its French source, the user turn sent to the model and the fields
kept from its answer.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.core import content_i18n
from app.core.content_i18n import (
    LIST_FIELDS,
    PRODUCT_FIELDS,
    clean_translations,
    list_items,
    source_digest,
    translation_status,
)
from app.features.ai_writing.prompts import translate_user_turn
from app.features.ai_writing.schemas import TranslatedField, TranslationCopy
from app.features.ai_writing.validate import (
    Issue,
    check_translation,
    check_translation_draft,
    translation_limit,
)

BASE = {
    "name": "ASUS ExpertBook B1",
    "description": "Portable 15,6 pouces, 16 Go.",
    "long_description": "<p>Pour le travail.</p>",
    "seo_title": "",
    "seo_description": "",
}


def _codes(issues: list[Issue]) -> set[tuple[str, str, bool]]:
    return {(i.field, i.code, i.blocking) for i in issues}


# --------------------------------------------------------------------------
# content_i18n: a list field


def test_features_is_a_translated_list_field() -> None:
    assert "features" in PRODUCT_FIELDS
    assert "features" in LIST_FIELDS
    assert content_i18n.PRODUCT_LIST_FIELDS == ("features",)


def test_list_items_accepts_a_list_or_lines() -> None:
    assert list_items(["  A ", "", None, "B"]) == ["A", "B"]
    assert list_items("A\n\n  B  \n") == ["A", "B"]
    assert list_items(None) == []
    assert list_items(42) == []


def test_list_digest_follows_the_items() -> None:
    one = {**BASE, "features": ["Écran 15,6 pouces", "16 Go"]}
    same = {**BASE, "features": [" Écran 15,6 pouces ", "", "16 Go"]}
    as_lines = {**BASE, "features": "Écran 15,6 pouces\n16 Go"}
    reordered = {**BASE, "features": ["16 Go", "Écran 15,6 pouces"]}
    changed = {**BASE, "features": ["Écran 15,6 pouces", "32 Go"]}
    merged = {**BASE, "features": ["Écran 15,6 pouces 16 Go"]}
    digest = source_digest(one, PRODUCT_FIELDS)
    assert source_digest(same, PRODUCT_FIELDS) == digest
    assert source_digest(as_lines, PRODUCT_FIELDS) == digest
    for other in (reordered, changed, merged):
        assert source_digest(other, PRODUCT_FIELDS) != digest
    # No highlight at all differs from one empty highlight only by nothing.
    assert source_digest({**BASE, "features": []}, PRODUCT_FIELDS) == source_digest(
        {**BASE, "features": None}, PRODUCT_FIELDS
    )


def test_clean_translations_keeps_list_items_and_stamps_the_source() -> None:
    source = {**BASE, "features": ["Écran 15,6 pouces", "16 Go"]}
    cleaned = clean_translations(
        {
            "en": {
                "name": "ASUS ExpertBook B1",
                "features": ["  15.6-inch screen ", "", "16 GB"],
                content_i18n.REFRESH_KEY: True,
            }
        },
        previous=None,
        source_values=source,
        fields=PRODUCT_FIELDS,
    )
    entry = cleaned["en"]
    assert entry["features"] == ["15.6-inch screen", "16 GB"]
    assert entry["_source"] == source_digest(source, PRODUCT_FIELDS)
    status = translation_status(cleaned, source, PRODUCT_FIELDS, locales=["en"])
    assert status == {"en": "ok"}
    # A new French highlight: the English is « à revoir ».
    edited = {**source, "features": [*source["features"], "Wi-Fi 6"]}
    assert translation_status(cleaned, edited, PRODUCT_FIELDS, locales=["en"]) == {
        "en": "stale"
    }


# --------------------------------------------------------------------------
# The checks of a translation


def test_a_changed_number_is_a_warning() -> None:
    issues = check_translation(
        "product",
        "description",
        "15.6-inch laptop, 32 GB.",
        "Portable 15,6 pouces, 16 Go.",
        [],
    )
    codes = _codes(issues)
    assert ("description", "number_mismatch", False) in codes
    detail = next(i.detail for i in issues if i.code == "number_mismatch")
    assert "32" in (detail or "") and "16" in (detail or "")


def test_the_same_numbers_with_a_decimal_point_are_fine() -> None:
    issues = check_translation(
        "product",
        "description",
        "15.6-inch laptop, 16 GB.",
        "Portable 15,6 pouces, 16 Go.",
        [],
    )
    assert "number_mismatch" not in {i.code for i in issues}


def test_a_dropped_reference_and_a_translated_glossary_term_warn() -> None:
    issues = check_translation(
        "product",
        "name",
        "Notebook B1",
        "ASUS ExpertBook B1502CVA-NJ1234X",
        ["ExpertBook", "B1502CVA-NJ1234X"],
    )
    codes = {i.code for i in issues}
    assert "reference_mismatch" in codes
    assert "glossary_term_missing" in codes


def test_a_price_the_french_does_not_have_blocks() -> None:
    issues = check_translation(
        "product",
        "description",
        "A 15.6-inch laptop for only 150,000 XPF.",
        "Portable 15,6 pouces.",
        [],
    )
    assert ("description", "price", True) in _codes(issues)


def test_lengths_and_item_counts() -> None:
    assert translation_limit("product", "seo_title") == 70
    assert translation_limit("blog_post", "product_label:abc") == 80
    too_long = check_translation("product", "seo_title", "x" * 71, "titre", [])
    assert ("seo_title", "too_long", True) in _codes(too_long)
    fewer = check_translation(
        "product", "features", ["16 GB"], ["16 Go", "Écran 15,6 pouces"], []
    )
    assert ("features", "item_count_mismatch", False) in _codes(fewer)


def test_an_untranslated_field_is_reported() -> None:
    issues = check_translation_draft(
        "product",
        {"name": "ASUS ExpertBook B1"},
        {"name": "ASUS ExpertBook B1", "description": "Portable."},
        ["ASUS"],
    )
    assert ("description", "not_translated", False) in _codes(issues)


# --------------------------------------------------------------------------
# Prompt and output


def test_user_turn_carries_fields_glossary_and_limits() -> None:
    turn = translate_user_turn(
        {
            "name": "ASUS ExpertBook B1",
            "features": ["Écran 15,6 pouces", "16 Go"],
        },
        glossary=["ASUS", "B1502CVA-NJ1234X"],
        limits={"name": 255},
        instructions="Ton sobre <b>",
    )
    assert "<texte_source>" in turn and "<glossaire>" in turn
    assert 'id="name"' in turn and 'max="255"' in turn
    assert "Écran 15,6 pouces" in turn and "B1502CVA-NJ1234X" in turn
    assert "<consignes>" in turn and "<b>" not in turn
    assert "English" in turn


def test_draft_fields_keeps_only_the_source_fields() -> None:
    copy = TranslationCopy(
        fields=[
            TranslatedField(field="features", text="", items=["15.6-inch", " "]),
            TranslatedField(field="name", text="  ASUS ExpertBook B1 ", items=[]),
            TranslatedField(field="price", text="150,000 XPF", items=[]),
            TranslatedField(field="name", text="second answer", items=[]),
            TranslatedField(field="description", text="  ", items=[]),
        ],
        notes=[],
    )
    wanted = {"name": "x", "description": "y", "features": ["a"]}
    assert copy.draft_fields(wanted, LIST_FIELDS) == {
        "name": "ASUS ExpertBook B1",
        "features": ["15.6-inch"],
    }


def test_storefront_shows_the_english_highlights() -> None:
    product = SimpleNamespace(
        name="ASUS ExpertBook B1",
        features=["Écran 15,6 pouces", "16 Go"],
        translations={"en": {"features": ["15.6-inch screen", "16 GB"]}},
    )
    content_i18n.localize(product, PRODUCT_FIELDS, lang="en")
    assert product.features == ["15.6-inch screen", "16 GB"]
    assert product.name == "ASUS ExpertBook B1"
    untranslated = SimpleNamespace(features=["16 Go"], translations={})
    content_i18n.localize(untranslated, PRODUCT_FIELDS, lang="en")
    assert untranslated.features == ["16 Go"]
