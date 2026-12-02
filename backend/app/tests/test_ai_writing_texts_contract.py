"""The contract of the lot 6 step 2 content types (configurations, their
components, categories, pages, homepage sections and SEO, characteristic
labels), on every registered adapter. No network, no database."""

from __future__ import annotations

import inspect
import re
import uuid
from types import SimpleNamespace

import pytest

from app.core import content_i18n
from app.features.ai_writing import prompts
from app.features.ai_writing.adapters import (
    _text,
    category,
    content_page,
    homepage,
    pack,
)
from app.features.ai_writing.adapters._text import (
    FORBIDDEN_FACT_WORDS,
    SheetBuilder,
    TextAdapter,
)
from app.features.ai_writing.registry import BaseAdapter, adapters, get_adapter
from app.features.ai_writing.validate import legal_markers, markers_kept
from app.features.content.legal_templates import LEGAL_TEMPLATE_SLUGS
from app.features.content.models import HOMEPAGE_SEO_FIELDS

# Lot 6, step 2's types (step 3's media images are tested with the images).
TEXT_ADAPTERS = [
    a
    for a in adapters()
    if isinstance(a, TextAdapter) and a.entity_type != "media_asset"
]
SUPERUSER = SimpleNamespace(id=uuid.uuid4(), is_superuser=True, staff_role=None)
WRITER = SimpleNamespace(id=uuid.uuid4(), is_superuser=False, staff_role="writer")

#: The limits of the plan (§16), per type and field.
LIMITS: dict[str, dict[str, int | None]] = {
    "pack": {"name": 120, "summary": 300, "description": 20000},
    "pack_item": {"note": 160},
    "category": {"display_name": 100, "description": 500},
    "content_page": {"title": 200, "body_html": None},
    "homepage_block": {
        "title": 200,
        "subtitle": 500,
        "cta_label": 60,
        "body_html": 20000,
        "alt": 255,
    },
    "homepage_seo": {"title": 70, "description": 170},
    "spec_definition": {},
}


def test_every_lot_6_type_is_registered() -> None:
    assert [a.entity_type for a in TEXT_ADAPTERS] == list(LIMITS)


@pytest.mark.parametrize("adapter", TEXT_ADAPTERS, ids=lambda a: a.entity_type)
def test_limits_and_translated_fields(adapter: BaseAdapter) -> None:
    assert {f.name: f.limit for f in adapter.fields} == LIMITS[adapter.entity_type]
    tuples = [
        v
        for k, v in vars(content_i18n).items()
        if k.endswith("_FIELDS") and isinstance(v, tuple)
    ] + [HOMEPAGE_SEO_FIELDS]
    assert adapter.translation_fields in tuples
    # A drafted field that has a translation is one the i18n tuple lists.
    assert set(adapter.translation_html) <= set(adapter.translation_fields)
    for name in adapter.field_names:
        assert name in adapter.translation_fields, name


@pytest.mark.parametrize("adapter", TEXT_ADAPTERS, ids=lambda a: a.entity_type)
def test_superusers_only(adapter: BaseAdapter) -> None:
    for mode in (*adapter.modes, "translate"):
        assert adapter.can_request(SUPERUSER, mode)
        assert not adapter.can_request(WRITER, mode)
    assert adapter.can_accept(SUPERUSER) and not adapter.can_accept(WRITER)


@pytest.mark.parametrize(
    "adapter",
    [a for a in TEXT_ADAPTERS if "fill" in a.modes],
    ids=lambda a: a.entity_type,
)
def test_prompts_are_frozen_and_thin_data_calls_nothing(adapter: BaseAdapter) -> None:
    for mode in adapter.modes:
        task = adapter.task_for(mode)
        assert task in prompts.SYSTEM_BY_TASK, task
        assert prompts.VERSION_BY_TASK[task].startswith(
            "text-advice-" if mode == "advise" else "texts-"
        )
    # A sheet with only its identity and no person's fact: never sent.
    builder = SheetBuilder(adapter.entity_type)
    builder.add("Nom", "x", identity=True)
    sheet = builder.build({})
    assert adapter.thin_data(sheet, 1)
    assert adapter.missing(sheet, 1)
    # The output model has every field, its facts and what is missing.
    schema = adapter.output_schema.model_json_schema()
    assert set(schema["properties"]) == {
        *adapter.field_names,
        "facts_used",
        "missing_facts",
    }


_LABEL = re.compile(r"""\.add\(\s*f?["']([^"']+)["']""")


@pytest.mark.parametrize(
    "module", [_text, pack, category, content_page, homepage], ids=lambda m: m.__name__
)
def test_no_fact_is_named_after_a_price_a_stock_a_supplier_or_a_contact(
    module: object,
) -> None:
    labels = _LABEL.findall(inspect.getsource(module))  # type: ignore[arg-type]
    for label in labels:
        words = re.findall(r"[\wé-]+", label.lower())
        for word in FORBIDDEN_FACT_WORDS:
            assert word not in words, (module, label)


def test_legal_pages_are_advice_only_and_markers_are_guarded() -> None:
    adapter = get_adapter("content_page")
    assert {"proofread", "missing_info"} == set(adapter.text_advice_kinds)
    for slug in LEGAL_TEMPLATE_SLUGS:
        with pytest.raises(Exception) as refused:
            adapter.check_fill(SimpleNamespace(slug=slug))
        assert getattr(refused.value, "code", None) == "ai.legal_fill_refused"
    adapter.check_fill(SimpleNamespace(slug="livraison"))
    before = "<p>RCS [À COMPLÉTER : numéro RCS] et [À COMPLÉTER : capital]</p>"
    assert len(legal_markers(before)) == 2
    assert markers_kept(before, before.replace("<p>RCS", "<p>Le RCS"))
    assert not markers_kept(before, "<p>RCS 123</p>")
    assert not markers_kept(before, before.replace("numéro RCS", "RCS"))


def test_a_section_drafts_only_the_fields_of_its_kind() -> None:
    adapter = get_adapter("homepage_block")
    hero = SimpleNamespace(kind="hero", media_id=None, image_url=None)
    assert adapter.entity_fields(hero) == ("title", "subtitle", "cta_label")
    hero.image_url = "/x.webp"
    assert "alt" in adapter.entity_fields(hero)
    text = SimpleNamespace(kind="rich_text", media_id=None, image_url=None)
    assert adapter.entity_fields(text) == ("title", "body_html")
    other = SimpleNamespace(kind="featured", media_id=None, image_url=None)
    assert adapter.entity_fields(other) == ("title", "subtitle")
