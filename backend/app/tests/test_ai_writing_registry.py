"""The content-type registry of the AI writing (lot 6, step 1): the contract
every adapter keeps, the payload read against it, the checker on field
specs, the client accepting content blocks. No network, no database."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core import content_i18n
from app.core.errors import AppError
from app.features.ai_writing import client, costs
from app.features.ai_writing.facts import Fact, FactSheet
from app.features.ai_writing.registry import (
    BaseAdapter,
    adapters,
    field_limits,
    get_adapter,
    translatable_types,
)
from app.features.ai_writing.run import resolve
from app.features.ai_writing.schemas import (
    FIELD_LIMITS,
    BlogAssistRequest,
    GenerationCreate,
    ProductCopy,
)
from app.features.ai_writing.validate import check_blog_field, check_field
from app.features.content.models import HOMEPAGE_SEO_FIELDS

ADAPTERS = adapters()
CATALOGUE = Path(__file__).resolve().parents[3] / "shared/utils/src/apiErrors"
I18N_TUPLES = {
    name: value
    for name, value in vars(content_i18n).items()
    if name.endswith("_FIELDS") and isinstance(value, tuple)
}
# The homepage SEO's tuple lives with its model.
I18N_TUPLES["HOMEPAGE_SEO_FIELDS"] = HOMEPAGE_SEO_FIELDS
LOTS_1_TO_5 = ("product", "brand", "brand_highlight", "blog_post")
SUPERUSER = SimpleNamespace(id=uuid.uuid4(), is_superuser=True, staff_role=None)
WRITER = SimpleNamespace(id=uuid.uuid4(), is_superuser=False, staff_role="writer")
EDITOR = SimpleNamespace(id=uuid.uuid4(), is_superuser=False, staff_role="editor")
NOBODY = SimpleNamespace(id=uuid.uuid4(), is_superuser=False, staff_role=None)


def test_the_four_types_of_lots_1_to_5_are_registered_first() -> None:
    assert [a.entity_type for a in ADAPTERS][:4] == list(LOTS_1_TO_5)
    assert translatable_types()[:4] == LOTS_1_TO_5
    # The journal's task names are kept.
    assert [a.task_for(a.modes[0]) for a in ADAPTERS[:4]] == [
        "product_sheet",
        "brand_sheet",
        "brand_highlight",
        "blog_assist",
    ]


@pytest.mark.parametrize("adapter", ADAPTERS, ids=lambda a: a.entity_type)
def test_adapter_contract(adapter: BaseAdapter) -> None:
    # Only a translate-only type has no field of its own.
    assert adapter.fields or not adapter.modes, "a type without fields"
    for spec in adapter.fields:
        # Every plain-text field has a limit; HTML may be long.
        assert spec.html or spec.limit is not None, spec.name
        if spec.list_:
            assert spec.max_items and spec.limit
    # The translated fields come from core/content_i18n.
    assert adapter.translation_fields in I18N_TUPLES.values()
    assert set(adapter.translation_html) <= set(adapter.translation_fields)
    assert adapter.not_found_code
    assert set(adapter.modes) <= {"fill", "advise"}
    assert bool(adapter.advice_kinds) == ("advise" in adapter.modes)
    if "fill" in adapter.modes:
        assert adapter.output_schema is not None and adapter.task


@pytest.mark.parametrize("adapter", ADAPTERS, ids=lambda a: a.entity_type)
def test_roles(adapter: BaseAdapter) -> None:
    for mode in adapter.modes:
        assert adapter.can_request(SUPERUSER, mode)
        assert not adapter.can_request(NOBODY, mode)
    assert adapter.can_accept(SUPERUSER)
    for user in (WRITER, EDITOR, NOBODY):
        assert not adapter.can_accept(user)
        assert not adapter.can_request(user, "fill")
        assert not adapter.can_request(user, "translate")
    # Lot 6, step 3: the editorial roles also get advice on the images of
    # the blog and of the pages (never a draft).
    editorial = adapter.entity_type in {"blog_post", "media_asset"}
    for user in (WRITER, EDITOR):
        assert adapter.can_request(user, "advise") is editorial
        assert adapter.describe(user)["can_request"] is editorial
    if adapter.translation_fields:
        assert adapter.can_request(SUPERUSER, "translate")


def test_descriptors_for_a_writer_and_a_superuser() -> None:
    blog = get_adapter("blog_post").describe(WRITER)
    assert blog["modes"] == ["advise"]
    assert blog["advice_kinds"] == ["outline", "summary", "proofread", "translate"]
    assert blog["translatable"] is False and blog["can_accept"] is False
    assert blog["image_kinds"] == ["image_plan", "image_check"]
    product = get_adapter("product").describe(SUPERUSER)
    assert product["modes"] == ["fill"] and product["can_accept"] is True
    by_name = {f["name"]: f for f in product["fields"]}
    assert by_name["features"]["list"] is True
    assert by_name["features"]["max_items"] == 6
    assert by_name["name"]["forced"] is True
    # Lot 6, step 3: what the sheet's images lack, an advice; no text
    # advice, so no « Conseiller » mode.
    assert product["images"] is True
    assert product["image_kinds"] == ["sheet_images"]
    assert product["image_alt"] is False


def test_derived_views_are_those_of_lots_1_and_2() -> None:
    assert FIELD_LIMITS == {
        "name": 100,
        "description": 500,
        "long_description": 20000,
        "seo_title": 70,
        "seo_description": 160,
        "quote_title": 120,
        "quote_text": 300,
        "label": 60,
        "pitch": 240,
    }
    assert {k: v for k, v in field_limits().items() if k in FIELD_LIMITS} == (
        FIELD_LIMITS
    )


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_new_error_codes_are_in_the_catalogues(lang: str) -> None:
    catalogue = json.loads((CATALOGUE / f"{lang}.json").read_text("utf-8"))
    for code in (
        "ai.unknown_content_type",
        "ai.mode_not_allowed",
        "ai.field_not_allowed",
    ):
        assert code in catalogue


# --------------------------------------------------------------------------
# Reading a payload


def _ask(**values: Any) -> GenerationCreate:
    return GenerationCreate(entity_id=uuid.uuid4(), **values)


def test_legacy_and_generic_payloads_read_the_same() -> None:
    legacy = resolve(_ask())
    assert (legacy.entity_type, legacy.mode, legacy.task) == (
        "product",
        "fill",
        "product_sheet",
    )
    brand = resolve(_ask(task="brand_sheet", entity_type="brand"))
    assert brand.task == resolve(_ask(entity_type="brand")).task == "brand_sheet"
    blog = resolve(
        _ask(
            task="blog_assist",
            entity_type="blog_post",
            blog=BlogAssistRequest(mode="outline", brief="Un guide", audience="TPE"),
        )
    )
    assert (blog.mode, blog.task, blog.advice_kind) == (
        "advise",
        "blog_assist",
        "outline",
    )
    assert blog.instructions == "Un guide"
    assert blog.context == {"audience": "TPE"}
    translate = resolve(_ask(task="translate", entity_type="blog_post"))
    assert (translate.mode, translate.task) == ("translate", "translate")


@pytest.mark.parametrize(
    ("values", "code", "status"),
    [
        ({"entity_type": "spaceship"}, "ai.unknown_content_type", 422),
        ({"entity_type": "product", "mode": "advise"}, "ai.mode_not_allowed", 400),
        (
            {"entity_type": "blog_post", "mode": "advise", "advice_kind": "poem"},
            "ai.mode_not_allowed",
            400,
        ),
        ({"entity_type": "blog_post"}, "ai.mode_not_allowed", 400),
        ({"fields": ["base_price"]}, "ai.field_not_allowed", 400),
        ({"task": "brand_sheet"}, "ai.task.unsupported", 400),
        (
            {"task": "blog_assist", "entity_type": "blog_post"},
            "ai.task.unsupported",
            400,
        ),
        ({"task": "sing"}, "ai.task.unsupported", 400),
    ],
)
def test_refused_payloads(values: dict[str, Any], code: str, status: int) -> None:
    with pytest.raises(AppError) as refused:
        resolve(_ask(**values))
    assert (refused.value.code, refused.value.status_code) == (code, status)


def test_a_draft_keeps_its_short_instructions_an_advice_may_have_a_brief() -> None:
    with pytest.raises(ValueError):
        _ask(instructions="x" * 1001)
    ask = _ask(
        entity_type="blog_post",
        mode="advise",
        advice_kind="outline",
        instructions="x" * 1500,
    )
    assert len(resolve(ask).instructions or "") == 1500


def test_texts_and_images_are_capped() -> None:
    # Lot 6, step 3: up to 12 ids pass the payload, the help's own maximum
    # answers ``ai.too_many_images``.
    _ask(image_ids=[uuid.uuid4() for _ in range(12)])
    with pytest.raises(ValueError):
        _ask(image_ids=[uuid.uuid4() for _ in range(13)])
    with pytest.raises(ValueError):
        _ask(texts={f"f{i}": "x" for i in range(21)})


# --------------------------------------------------------------------------
# The checker on field specs


def _sheet(kind: str = "product") -> FactSheet:
    sheet = FactSheet(
        facts=[Fact(id="F1", label="Mémoire", value="16 Go")],
        human=[],
        has_icecat=True,
        linked=[],
        suspicious=False,
        source_texts=[],
        variant_values=[],
        current={},
        kind=kind,
    )
    sheet.index.add("Mémoire 16 Go")
    return sheet


@pytest.mark.parametrize("adapter", ADAPTERS[:3], ids=lambda a: a.entity_type)
def test_check_field_on_a_spec_is_the_legacy_check(adapter: BaseAdapter) -> None:
    sheet = _sheet(adapter.entity_type)
    values: dict[str, Any] = {
        "features": ["x" * 130, "Garantie 3 ans"],
        "long_description": "<h1>Titre</h1><p>Prix 12 000 F</p>" + "y" * 20001,
    }
    for spec in adapter.fields:
        value = values.get(spec.name, "Le meilleur, " + "z" * 600)
        assert check_field(spec.name, value, sheet, spec=spec) == check_field(
            spec.name, value, sheet
        ), spec.name


def test_service_claims_follow_the_adapter() -> None:
    sheet = _sheet("product")
    text = "Garantie et SAV à Papeete."
    codes = {i.code for i in check_field("quote_text", text, sheet)}
    assert "service_claim_without_fact" not in codes
    codes = {
        i.code for i in check_field("quote_text", text, sheet, service_claims=True)
    }
    assert "service_claim_without_fact" in codes


def test_blog_field_checks_are_unchanged() -> None:
    sheet = _sheet("blog_post")
    long = "a" * 301
    assert [i.code for i in check_blog_field("excerpt", long, sheet)][:1] == [
        "too_long"
    ]
    assert not [
        i
        for i in check_blog_field("body_html", "b" * 90000, sheet)
        if i.code == "too_long"
    ]
    codes = {i.code for i in check_blog_field("body_html", "<h1>x</h1>", sheet)}
    assert "html_removed" in codes


# --------------------------------------------------------------------------
# The client and the costs


def _copy() -> type[ProductCopy]:
    return ProductCopy


def test_a_string_user_turn_gives_the_same_request_as_before() -> None:
    system = [{"type": "text", "text": "rules", "cache_control": {"type": "ephemeral"}}]
    kwargs = client.request_kwargs(
        system=system,
        user="Here are the facts.",
        schema=_copy(),
        model="claude-opus-5-5",
        effort="medium",
    )
    expected = {
        "model": "claude-opus-5-5",
        "max_tokens": client.MAX_TOKENS,
        "system": system,
        "messages": [{"role": "user", "content": "Here are the facts."}],
        "output_config": {
            "effort": "medium",
            "format": client.output_format(ProductCopy),
        },
        "betas": [client.FALLBACK_BETA],
        "fallbacks": "default",
    }
    assert json.dumps(kwargs, sort_keys=True) == json.dumps(expected, sort_keys=True)
    batch = client.batch_request(
        custom_id="g1",
        system=system,
        user="Here are the facts.",
        schema=_copy(),
        model="claude-opus-5-5",
        effort="low",
    )
    assert batch["params"]["messages"] == [
        {"role": "user", "content": "Here are the facts."}
    ]


def test_a_list_of_blocks_is_sent_as_content() -> None:
    blocks: list[dict[str, Any]] = [
        {
            "type": "image",
            "source": {"type": "base64", "media_type": "image/webp", "data": "AAAA"},
        },
        {"type": "text", "text": "Here are the facts."},
    ]
    kwargs = client.request_kwargs(
        system=[],
        user=blocks,
        schema=_copy(),
        model="claude-haiku-5-5",
        effort="low",
    )
    assert kwargs["messages"] == [{"role": "user", "content": blocks}]
    assert "betas" not in kwargs


def test_image_tokens_count_as_input() -> None:
    base = costs.estimate("claude-opus-5-5")
    assert costs.estimate("claude-opus-5-5", image_tokens=0) == base
    more = costs.estimate("claude-opus-5-5", image_tokens=1_000_000)
    assert more - base == costs.PRICES["claude-opus-5-5"].input
