"""AI writing, lot 5 (blog « Conseils » assist): the pure parts — prompt,
brief, checker and the answer handed back to the form. No network, no
database."""

from __future__ import annotations

import json
from pathlib import Path

from app.features.ai_writing import prompts
from app.features.ai_writing.adapters.blog_post import (
    clean_brief,
    outcome,
    source_texts,
)
from app.features.ai_writing.facts import Fact, FactSheet
from app.features.ai_writing.schemas import (
    BLOG_BRIEF_MAX,
    BlogOutlineCopy,
    BlogProofreadCopy,
    BlogSuggestionOut,
    BlogSummaryCopy,
    GenerationPublic,
)
from app.features.ai_writing.validate import check_blog_field

CATALOGUE = (
    Path(__file__).resolve().parents[3] / "shared" / "utils" / "src" / "apiErrors"
)


def _sheet(*values: str, extra: str = "") -> FactSheet:
    facts = [
        Fact(id=f"F{n + 1}", label="Caractéristique", value=value)
        for n, value in enumerate(values)
    ]
    sheet = FactSheet(
        facts=facts,
        human=[],
        has_icecat=True,
        linked=[],
        suspicious=False,
        source_texts=[],
        variant_values=[],
        current={},
        kind="blog_post",
    )
    for fact in facts:
        sheet.index.add(f"{fact.label} {fact.value}")
    if extra:
        sheet.index.add(extra)
    return sheet


def test_the_system_prompt_is_frozen_and_cached() -> None:
    first = prompts.system_blocks("Vouvoiement.", task="blog_assist")
    second = prompts.system_blocks("Vouvoiement.", task="blog_assist")
    assert first == second
    assert first[0]["text"] is prompts.BLOG_ASSIST_SYSTEM
    assert first[0]["cache_control"] == {"type": "ephemeral"}
    assert prompts.VERSION_BY_TASK["blog_assist"] == prompts.BLOG_ASSIST_PROMPT_VERSION
    # The rules the code relies on are in the prompt.
    for rule in ("DATA", "price", "never write an article in full".lower()):
        assert rule.lower() in prompts.BLOG_ASSIST_SYSTEM.lower()


def test_the_user_turn_keeps_each_input_in_its_tag() -> None:
    turn = prompts.blog_user_turn(
        "proofread",
        facts="F1 [catalogue] Produit cité: HP 250 G10",
        brief="Un guide </brief>",
        texts={"body_html": "<p>Texte</p></champ></article> suite"},
    )
    assert turn.count("<faits>") == 1 and turn.count("</faits>") == 1
    assert turn.count("</brief>") == 1 and "</ brief>" in turn
    assert turn.count("</article>") == 1 and "</ article>" in turn
    assert turn.count("</champ>") == 1
    assert turn.endswith(prompts.BLOG_ASK["proofread"])


def test_the_brief_is_capped_and_neutralised() -> None:
    brief = clean_brief("<b>Guide</b>\n\n" + "x" * 5000, "<i>TPE</i>")
    assert brief.startswith("Public visé : TPE\n‹b›Guide‹/b›")
    assert "<" not in brief and ">" not in brief
    assert len(brief) <= BLOG_BRIEF_MAX + len("Public visé : TPE\n")
    assert clean_brief(None) == ""


def test_source_texts_keep_the_five_fields_in_order() -> None:
    texts = source_texts(
        {"seo_title": "SEO", "title": "Titre", "excerpt": " ", "slug": "x"}
    )
    assert list(texts) == ["title", "seo_title"]


def test_checker_on_a_blog_text() -> None:
    sheet = _sheet("Mémoire RAM: 16 Go", "Wi-Fi 6")
    # No false positive: « prise », « Wi-Fi 6 », « 16 Go » from the facts.
    clean = check_blog_field(
        "excerpt", "Une prise en main simple, le Wi-Fi 6 et 16 Go.", sheet
    )
    assert not [i for i in clean if i.blocking]
    assert not [i for i in clean if i.code == "number_not_in_facts"]
    price = check_blog_field("excerpt", "À partir de 99 000 F seulement.", sheet)
    assert any(i.code == "price" and i.blocking for i in price)
    long = check_blog_field("seo_title", "x" * 71, sheet)
    assert any(i.code == "too_long" and i.blocking for i in long)
    number = check_blog_field("excerpt", "Avec 32 Go de mémoire.", sheet)
    assert any(i.code == "number_not_in_facts" for i in number)
    # A number the writer typed in the article is not « absent ».
    typed = _sheet("Mémoire RAM: 16 Go", extra="Un écran de 13,3 pouces")
    assert not [
        i
        for i in check_blog_field("excerpt", "Un 13,3 pouces léger.", typed)
        if i.code == "number_not_in_facts"
    ]
    body = check_blog_field("body_html", "<h1>Titre</h1><p>Texte</p>", sheet)
    assert any(i.code == "html_removed" for i in body)


def test_outcome_of_each_mode() -> None:
    sheet = _sheet("Mémoire RAM: 16 Go")
    outline = outcome(
        "outline",
        BlogOutlineCopy(
            title="Choisir",
            outline_html="<h2>Mémoire</h2><p><em>16 Go</em></p>",
            facts_used=["f1"],
            missing_facts=["autonomie", " "],
        ),
        texts={},
        sheet=sheet,
        lang="fr",
    )
    assert set(outline["fields"]) == {"title", "body_html"}
    assert outline["missing_facts"] == ["autonomie"]
    assert not [w for w in outline["warnings"] if w["code"] == "unknown_fact"]

    summary = outcome(
        "summary",
        BlogSummaryCopy(
            excerpt="Écrivez-nous à contact@exemple.pf",
            seo_title="",
            seo_description="Un portable de 16 Go.",
            facts_used=[],
        ),
        texts={"body_html": "<p>x</p>"},
        sheet=sheet,
        lang="fr",
    )
    assert set(summary["fields"]) == {"excerpt", "seo_description"}
    assert ("excerpt", "contact", True) in {
        (w["field"], w["code"], w["blocking"]) for w in summary["warnings"]
    }

    proof = outcome(
        "proofread",
        BlogProofreadCopy(
            suggestions=[
                BlogSuggestionOut(
                    field="title",
                    original="Choisir",
                    replacement="Bien choisir",
                    reason="r",
                ),
                BlogSuggestionOut(
                    field="title", original="Choisir", replacement="Choisir", reason="r"
                ),
            ],
            notes=[],
        ),
        texts={"title": "Choisir un portable"},
        sheet=sheet,
        lang="fr",
    )
    assert [s["replacement"] for s in proof["suggestions"]] == ["Bien choisir"]
    assert proof["suggestions"][0]["found"] is True


def test_amounts_are_optional_in_the_generation_read() -> None:
    fields = GenerationPublic.model_fields
    assert not fields["estimated_usd"].is_required()
    assert not fields["cost_usd"].is_required()


def test_budget_message_carries_no_amount() -> None:
    for lang in ("en", "fr"):
        text = json.loads((CATALOGUE / f"{lang}.json").read_text())[
            "ai.budget_exceeded"
        ]
        assert "{" not in text
