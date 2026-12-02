"""The blog « Conseils » assist (lot 5): help for the editorial team.

Four modes, asked from the article's form (``task=blog_assist``):

- ``outline``: a working title and an outline from the writer's brief;
- ``summary``: the standfirst, the SEO title and the SEO description from
  the article's current texts;
- ``proofread``: spelling and clarity suggestions, applied one by one;
- ``translate``: the English version of the five texts of the article
  (``BLOG_POST_FIELDS``), through the translation prompt.

**The answer goes back to the form, never to the article.** It is kept on
the generation (``ai_generations.result``, the cost journal) and read by the
form; the writer edits it, saves, submits; an editor publishes as before.
No ``ai_drafts`` row, no write to ``blog_posts``.

The facts are the cited products only (``blog_post_products``), each with
its product fact sheet (lot 1 builder: whitelisted fields, never a price),
plus the article's section and brand. The brief is input like any other:
capped, neutralised, in its own tag, presented as data.

The editorial roles (« Rédacteur », « Responsable éditorial ») may ask for it
on an article they may edit; they never see an amount (the routes mask
them), only « budget reached ».
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.content_i18n import BLOG_POST_FIELDS, LIST_FIELDS
from app.core.errors import AppError
from app.core.i18n import default_locale
from app.core.operator_messages import alert
from app.features.ai_writing import budget, client, costs, prompts
from app.features.ai_writing.facts import (
    Fact,
    FactSheet,
    load_product_facts,
    looks_like_instructions,
    neutralise,
)
from app.features.ai_writing.models import AiGeneration, AiTask, GenerationStatus
from app.features.ai_writing.run import (
    finish_generation,
    interactive_model,
    reserve_and_enqueue,
)
from app.features.ai_writing.schemas import (
    BLOG_BODY_MAX,
    BLOG_BRIEF_MAX,
    BlogAssistRequest,
    BlogOutlineCopy,
    BlogProofreadCopy,
    BlogSummaryCopy,
    GenerationCreate,
    TranslationCopy,
)
from app.features.ai_writing.translate import TRANSLATE_EFFORT, target_lang
from app.features.ai_writing.translate import _glossary as glossary_of
from app.features.ai_writing.validate import (
    Issue,
    check_blog_fields,
    check_translation_draft,
    translation_limit,
)
from app.features.blog import service as blog_service
from app.features.blog.models import BlogPost, BlogPostProduct
from app.features.product.models.brand import Brand
from app.features.product.models.product import Product
from app.features.system import audit
from app.features.user.models.user import User

logger = logging.getLogger(__name__)

#: Facts of one cited product, at most (12 products: the sheet stays short).
PRODUCT_FACTS_MAX = 45
#: Proofreading suggestions kept, at most.
SUGGESTIONS_MAX = 40
#: The sections of the blog, as the model reads them.
KIND_LABELS: dict[str, str] = {
    "guide": "Guide d'achat ou pratique",
    "comparatif": "Comparatif",
    "actualite": "Actualité",
    "cas_client": "Cas client",
}
#: A blog assist's output model, per mode.
SCHEMAS: dict[str, type[Any]] = {
    "outline": BlogOutlineCopy,
    "summary": BlogSummaryCopy,
    "proofread": BlogProofreadCopy,
    "translate": TranslationCopy,
}


# --------------------------------------------------------------------------
# Inputs


def source_texts(texts: dict[str, Any] | None) -> dict[str, str]:
    """The article's non-blank texts in ``BLOG_POST_FIELDS`` order (the body
    capped at :data:`BLOG_BODY_MAX`)."""
    out: dict[str, str] = {}
    for name in BLOG_POST_FIELDS:
        value = str((texts or {}).get(name) or "").strip()
        if not value:
            continue
        out[name] = value[:BLOG_BODY_MAX] if name == "body_html" else value
    return out


def clean_brief(brief: str | None, audience: str | None = None) -> str:
    """The brief as one block of data: angle brackets neutralised, the
    audience on its own line, :data:`BLOG_BRIEF_MAX` characters at most."""
    lines = [
        line.replace("<", "‹").replace(">", "›").strip()
        for line in (brief or "").splitlines()
    ]
    text = "\n".join(line for line in lines if line)[:BLOG_BRIEF_MAX]
    who = neutralise(audience, limit=200)
    if who:
        text = f"Public visé : {who}\n{text}".strip()
    return text


# --------------------------------------------------------------------------
# The fact sheet: the cited products only


async def _cited(session: AsyncSession, post: BlogPost) -> list[tuple[Product, str]]:
    rows = (
        await session.exec(
            select(BlogPostProduct, Product)
            .join(Product, col(Product.id) == col(BlogPostProduct.product_id))
            .where(col(BlogPostProduct.post_id) == post.id)
            .order_by(col(BlogPostProduct.position))
        )
    ).all()
    return [(product, (row.label or "").strip()) for row, product in rows]


async def blog_sheet(
    session: AsyncSession,
    post: BlogPost,
    *,
    kind: str | None = None,
    extra: list[str] | None = None,
) -> FactSheet:
    """The fact sheet of an article: its section and brand, then each cited
    product (name and label) followed by its own facts (no price), renumbered.
    ``extra`` (the brief, the article's texts) joins the checker's index
    only: a number the writer typed is not « absent from the facts »."""
    facts: list[Fact] = []

    def add(label: str, value: Any, **kw: Any) -> None:
        text = neutralise(str(value)) if value not in (None, "") else ""
        if text:
            facts.append(Fact(id=f"F{len(facts) + 1}", label=label, value=text, **kw))

    section = kind or post.kind
    add("Rubrique de l'article", KIND_LABELS.get(section, section), identity=True)
    if post.brand_id is not None:
        brand = await session.get(Brand, post.brand_id)
        if brand is not None:
            add("Marque de l'article", brand.name, identity=True)
    linked: list[str] = []
    suspicious = False
    has_icecat = False
    for product, label in await _cited(session, post):
        sheet = await load_product_facts(session, product)
        has_icecat = has_icecat or sheet.has_icecat
        suspicious = suspicious or sheet.suspicious
        add(
            "Produit cité",
            f"{product.name} — {label}" if label else product.name,
            identity=True,
        )
        linked.append(product.name)
        if product.vendor_part_number:
            linked.append(product.vendor_part_number)
        linked.extend(sheet.linked)
        kept = 0
        for fact in sheet.facts:
            if fact.label in {"Titre actuel", "Champs déjà relus par un humain"}:
                continue
            if kept >= PRODUCT_FACTS_MAX:
                break
            facts.append(
                Fact(
                    id=f"F{len(facts) + 1}",
                    label=fact.label,
                    value=fact.value,
                    source=fact.source,
                    lang=fact.lang,
                    variant=fact.variant,
                    identity=fact.identity,
                )
            )
            kept += 1
    sheet = FactSheet(
        facts=facts,
        human=[],
        has_icecat=has_icecat,
        linked=linked,
        suspicious=suspicious or any(looks_like_instructions(x) for x in extra or []),
        source_texts=[],
        variant_values=[],
        current={f: getattr(post, f, None) for f in BLOG_POST_FIELDS},
        kind="blog_post",
    )
    for fact in facts:
        sheet.index.add(f"{fact.label} {fact.value}")
    for text in extra or []:
        if text:
            sheet.index.add(neutralise(text))
    return sheet


# --------------------------------------------------------------------------
# Asking


def _empty() -> AppError:
    return AppError(
        code="ai.blog.empty",
        status_code=400,
        message="Nothing to work from: write a brief or the article's text first.",
        details={},
    )


def _forbidden() -> AppError:
    return AppError(
        code="blog.post.transition.forbidden",
        status_code=403,
        message="You cannot do this on this article.",
        details={"action": "ai_assist"},
    )


def _not_found(post_id: uuid.UUID) -> AppError:
    return AppError(
        code="blog.post.not_found",
        status_code=404,
        message="Article not found.",
        details={"entity_id": str(post_id)},
    )


def _estimate(model: str, mode: str, texts: dict[str, str], brief: str) -> Decimal:
    """A generous estimate: the fixed one, more for a long article (about
    three characters a token; a translation or a proofreading writes as
    much as it reads)."""
    size = sum(len(v) for v in texts.values()) + len(brief)
    read = 6_000 + size // 3
    written = 6_000 + (size // 3 if mode in {"translate", "proofread"} else 0)
    return max(
        costs.estimate(model),
        costs.estimate(model, input_tokens=read, output_tokens=written),
    )


async def request_blog_assist(
    session: AsyncSession, payload: GenerationCreate, actor: User
) -> AiGeneration:
    """Check the article and the role, reserve the budget, record the
    generation (with the form's texts) and queue it."""
    if payload.entity_type != "blog_post" or payload.blog is None:
        raise AppError(
            code="ai.task.unsupported",
            status_code=400,
            message="This kind of draft is not available yet.",
            details={"task": AiTask.BLOG_ASSIST.value, "lang": payload.lang or ""},
        )
    ask: BlogAssistRequest = payload.blog
    post = await session.get(BlogPost, payload.entity_id)
    if post is None:
        raise _not_found(payload.entity_id)
    if not blog_service.can_edit(actor, post):
        raise _forbidden()
    texts = source_texts(ask.texts.model_dump())
    brief = clean_brief(ask.brief, ask.audience)
    mode = ask.mode
    if mode == "outline" and not (brief or texts.get("title")):
        raise _empty()
    if mode in {"summary", "proofread"} and not texts.get("body_html"):
        raise _empty()
    if mode == "translate" and not texts:
        raise AppError(
            code="ai.translation.empty",
            status_code=400,
            message="Nothing to translate: the text in the shop's language is empty.",
            details={"entity_type": "blog_post", "entity_id": str(post.id)},
        )
    lang = target_lang(payload.lang) if mode == "translate" else default_locale()
    kind = (ask.kind or post.kind or "").strip() or post.kind
    sheet = await blog_sheet(session, post, kind=kind)
    model, effort = await interactive_model(session)
    generation = AiGeneration(
        task=AiTask.BLOG_ASSIST.value,
        entity_type="blog_post",
        entity_id=post.id,
        lang=lang,
        mode="interactive",
        model_requested=model,
        effort=TRANSLATE_EFFORT if mode == "translate" else effort,
        prompt_version=(
            prompts.TRANSLATE_PROMPT_VERSION
            if mode == "translate"
            else prompts.BLOG_ASSIST_PROMPT_VERSION
        ),
        facts_digest=sheet.digest,
        instructions=None,
        options={
            "mode": mode,
            "brief": brief or None,
            "kind": kind,
            "texts": texts,
        },
        requested_by_id=actor.id,
        estimated_usd=_estimate(model, mode, texts, brief),
    )
    return await reserve_and_enqueue(session, generation)


# --------------------------------------------------------------------------
# Running (the ARQ task)


def _ids(values: list[str]) -> list[str]:
    return [str(x).strip().upper() for x in values if str(x).strip()]


def _clip_list(values: list[str], limit: int = 20) -> list[str]:
    return [v.strip()[:300] for v in values if v and v.strip()][:limit]


def outcome(
    mode: str,
    output: Any,
    *,
    texts: dict[str, str],
    sheet: FactSheet,
    lang: str,
    glossary: list[str] | None = None,
) -> dict[str, Any]:
    """The answer kept on the generation and handed to the form: proposed
    texts, suggestions, the checker's warnings (pure: no database)."""
    fields: dict[str, str] = {}
    suggestions: list[dict[str, Any]] = []
    issues: list[Issue] = []
    missing: list[str] = []
    notes: list[str] = []
    if mode == "outline" and isinstance(output, BlogOutlineCopy):
        raw = {"title": output.title.strip(), "body_html": output.outline_html.strip()}
        fields = {k: v for k, v in raw.items() if v}
        issues = check_blog_fields(fields, _ids(output.facts_used), sheet, lang=lang)
        missing = _clip_list(output.missing_facts)
    elif mode == "summary" and isinstance(output, BlogSummaryCopy):
        raw = {
            "excerpt": output.excerpt.strip(),
            "seo_title": output.seo_title.strip(),
            "seo_description": output.seo_description.strip(),
        }
        fields = {k: v for k, v in raw.items() if v}
        issues = check_blog_fields(fields, _ids(output.facts_used), sheet, lang=lang)
    elif mode == "proofread" and isinstance(output, BlogProofreadCopy):
        for item in output.suggestions:
            field = item.field.strip()
            original, replacement = item.original, item.replacement
            if (
                field not in BLOG_POST_FIELDS
                or not original.strip()
                or original == replacement
                or len(suggestions) >= SUGGESTIONS_MAX
            ):
                continue
            index = len(suggestions)
            suggestions.append(
                {
                    "field": field,
                    "original": original,
                    "replacement": replacement,
                    "reason": item.reason.strip()[:200],
                    "found": original in texts.get(field, ""),
                }
            )
            # The checker on the corrected passage: a correction may not
            # bring a price, a contact or a number the data does not have.
            for issue in check_blog_fields({field: replacement}, [], sheet, lang=lang):
                if issue.field == "_sheet" or issue.code in {"too_long", "language"}:
                    continue
                issues.append(
                    Issue(
                        f"suggestion:{index}", issue.code, issue.blocking, issue.detail
                    )
                )
        if sheet.suspicious:
            issues.append(Issue("_sheet", "source_suspicious", False, None))
        notes = _clip_list(output.notes)
    elif mode == "translate" and isinstance(output, TranslationCopy):
        fields = {k: str(v) for k, v in output.draft_fields(texts, LIST_FIELDS).items()}
        issues = check_translation_draft(
            "blog_post", fields, texts, glossary or [], lang=lang
        )
        notes = _clip_list(output.notes)
    return {
        "mode": mode,
        "lang": lang,
        "fields": fields,
        "suggestions": suggestions,
        "warnings": [i.as_dict() for i in issues],
        "missing_facts": missing,
        "notes": notes,
    }


async def _glossary(
    session: AsyncSession, post: BlogPost, texts: dict[str, str]
) -> list[str]:
    names: list[str | None] = []
    if post.brand_id is not None:
        brand = await session.get(Brand, post.brand_id)
        names.append(brand.name if brand is not None else None)
    for product, _label in await _cited(session, post):
        names.extend([product.manufacturer, product.vendor_part_number])
    return glossary_of(*names, texts=dict(texts))


def _user_turn(
    mode: str,
    sheet: FactSheet,
    texts: dict[str, str],
    brief: str,
    *,
    lang: str,
    glossary: list[str],
) -> str:
    if mode == "translate":
        return prompts.translate_user_turn(
            texts,
            glossary=glossary,
            limits={
                f: limit
                for f in texts
                if (limit := translation_limit("blog_post", f)) is not None
            },
            lang=lang,
        )
    if mode == "outline":
        # The title, if any, helps the outline; the body is not needed.
        shown = {k: v for k, v in texts.items() if k == "title"}
    elif mode == "summary":
        shown = {
            k: (neutralise(v, limit=BLOG_BODY_MAX) if k == "body_html" else v)
            for k, v in texts.items()
            if k in {"title", "body_html"}
        }
    else:
        shown = dict(texts)
    return prompts.blog_user_turn(mode, facts=sheet.render(), brief=brief, texts=shown)


async def _close(session: AsyncSession, generation: AiGeneration) -> AiGeneration:
    session.add(generation)
    await session.commit()
    await session.refresh(generation)
    return generation


async def run_blog_assist(
    session: AsyncSession, generation: AiGeneration
) -> AiGeneration:
    """The ARQ side of a blog assist (the module is checked by
    :func:`~app.features.ai_writing.run.run_generation`). Commits; never
    writes to the article."""
    options = dict(generation.options or {})
    mode = str(options.get("mode") or "")
    schema = SCHEMAS.get(mode)
    post = await session.get(BlogPost, generation.entity_id)
    if schema is None or post is None:
        finish_generation(
            generation,
            GenerationStatus.FAILED,
            error_code="blog.post.not_found" if schema else "ai.task.unsupported",
        )
        return await _close(session, generation)
    texts = {k: str(v) for k, v in dict(options.get("texts") or {}).items()}
    brief = str(options.get("brief") or "")

    generation.status = GenerationStatus.RUNNING.value
    generation = await _close(session, generation)
    post = await session.get(BlogPost, generation.entity_id)
    assert post is not None

    sheet = await blog_sheet(
        session,
        post,
        kind=str(options.get("kind") or "") or None,
        extra=[brief, *texts.values()],
    )
    glossary = await _glossary(session, post, texts) if mode == "translate" else []
    style = str(await runtime_settings.get("ai_style_notes", session) or "")
    system = prompts.system_blocks(
        style,
        task=(
            AiTask.TRANSLATE.value if mode == "translate" else AiTask.BLOG_ASSIST.value
        ),
    )
    result = await client.call_structured(
        system=system,
        user=_user_turn(
            mode, sheet, texts, brief, lang=generation.lang, glossary=glossary
        ),
        schema=schema,
        model=generation.model_requested,
        effort=generation.effort or "medium",
    )
    generation.facts_digest = sheet.digest
    if result.status == "refused":
        finish_generation(generation, GenerationStatus.REFUSED, result=result)
    elif result.status != "succeeded" or result.output is None:
        finish_generation(generation, GenerationStatus.FAILED, result=result)
    else:
        answer = outcome(
            mode,
            result.output,
            texts=texts,
            sheet=sheet,
            lang=generation.lang,
            glossary=glossary,
        )
        empty = not (answer["fields"] or answer["suggestions"] or answer["notes"])
        if empty and mode != "proofread":
            # Paid, nothing usable came back.
            finish_generation(
                generation,
                GenerationStatus.FAILED,
                result=result,
                error_code="ai.invalid_output",
            )
        else:
            # A proofreading without a suggestion is an answer: all is well.
            generation.result = answer
            finish_generation(generation, GenerationStatus.SUCCEEDED, result=result)
    generation = await _close(session, generation)

    if result.error_code == "ai.auth_failed":
        await alert("ai.auth_failed", source="ai_writing")
    if result.cost is not None:
        for model in result.cost.unknown_models:
            await alert("ai.price_unknown", source="ai_writing", model=model)
    await audit.record(
        session=session,
        event="ai.generated",
        actor_id=generation.requested_by_id,
        details={
            "generation": str(generation.id),
            "entity": f"blog_post:{generation.entity_id}",
            "task": generation.task,
            "mode": mode,
            "lang": generation.lang,
            "status": generation.status,
            "model": generation.model_served or generation.model_requested,
            "cost_usd": str(generation.cost_usd),
        },
    )
    await budget.check_alerts(session)
    await session.refresh(generation)
    return generation


__all__ = [
    "KIND_LABELS",
    "PRODUCT_FACTS_MAX",
    "SCHEMAS",
    "SUGGESTIONS_MAX",
    "blog_sheet",
    "clean_brief",
    "outcome",
    "request_blog_assist",
    "run_blog_assist",
    "source_texts",
]
