"""Blog articles: the « Conseils » assist (lot 5), as the ``blog_post``
adapter of the registry (lot 6, mode ``advise``).

Four advice kinds, asked from the article's form (journal task
``blog_assist``; the lot 5 payload ``task=blog_assist`` + ``blog`` still
works):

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
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.content_i18n import (
    BLOG_POST_FIELDS,
    BLOG_POST_PRODUCT_FIELDS,
    LIST_FIELDS,
    clean_translations,
    translated_values,
)
from app.core.errors import AppError
from app.core.html_clean import clean_html_translations
from app.core.i18n import default_locale
from app.features.ai_writing import client, costs, prompts
from app.features.ai_writing.facts import (
    Fact,
    FactSheet,
    load_product_facts,
    looks_like_instructions,
    neutralise,
)
from app.features.ai_writing.images import (
    EntityImage,
    from_media,
    gather,
    html_images,
)
from app.features.ai_writing.models import AiGeneration, AiTask, GenerationStatus
from app.features.ai_writing.registry import BaseAdapter, superuser
from app.features.ai_writing.run import (
    AssistAsk,
    close,
    finish_generation,
    finish_run,
    interactive_model,
    reserve_and_enqueue,
)
from app.features.ai_writing.schemas import (
    BLOG_BODY_MAX,
    BLOG_BRIEF_MAX,
    BLOG_FIELD_SPECS,
    AdviceResult,
    AdviceSuggestion,
    BlogOutlineCopy,
    BlogProofreadCopy,
    BlogSummaryCopy,
    DraftWarning,
    TranslationCopy,
)
from app.features.ai_writing.translate import (
    TRANSLATE_EFFORT,
    TranslationSource,
    _brand_name,
    _merged_entry,
    _texts_of,
    own_texts,
    target_lang,
)
from app.features.ai_writing.translate import _glossary as glossary_of
from app.features.ai_writing.validate import (
    PRODUCT_LABEL_PREFIX,
    Issue,
    check_blog_fields,
    check_translation_draft,
    translation_limit,
)
from app.features.blog import service as blog_service
from app.features.blog.models import BlogPost, BlogPostProduct
from app.features.product.models.brand import Brand
from app.features.product.models.product import Product
from app.features.user.models.user import User
from app.features.user.staff import EDITORIAL_ROLES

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


def _tokens(mode: str, texts: dict[str, str], brief: str) -> tuple[int, int]:
    """``(read, written)``: the fixed estimate, more for a long article
    (about three characters a token; a translation or a proofreading
    writes as much as it reads)."""
    size = sum(len(v) for v in texts.values()) + len(brief)
    read = 6_000 + size // 3
    written = 6_000 + (size // 3 if mode in {"translate", "proofread"} else 0)
    return read, written


def _estimate(model: str, mode: str, texts: dict[str, str], brief: str) -> Decimal:
    """A generous estimate (never below the fixed one)."""
    read, written = _tokens(mode, texts, brief)
    return max(
        costs.estimate(model),
        costs.estimate(model, input_tokens=read, output_tokens=written),
    )


def _texts_and_brief(ask: AssistAsk) -> tuple[dict[str, str], str, str]:
    """The article's texts, the brief and the advice kind of a request."""
    texts = source_texts(ask.texts)
    brief = clean_brief(ask.instructions, ask.context.get("audience"))
    return texts, brief, str(ask.advice_kind or "")


def _check_inputs(post: BlogPost, mode: str, texts: dict[str, str], brief: str) -> None:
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


async def _load_checked(session: AsyncSession, ask: AssistAsk, actor: User) -> BlogPost:
    post = await session.get(BlogPost, ask.entity_id)
    if post is None:
        raise _not_found(ask.entity_id)
    if not blog_service.can_edit(actor, post):
        raise _forbidden()
    return post


async def request_blog_assist(
    session: AsyncSession, ask: AssistAsk, actor: User
) -> AiGeneration:
    """Check the article and the role, reserve the budget, record the
    generation (with the form's texts) and queue it."""
    post = await _load_checked(session, ask, actor)
    texts, brief, mode = _texts_and_brief(ask)
    _check_inputs(post, mode, texts, brief)
    lang = target_lang(ask.lang) if mode == "translate" else default_locale()
    kind = (ask.context.get("kind") or post.kind or "").strip() or post.kind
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
        return await close(session, generation)
    texts = {k: str(v) for k, v in dict(options.get("texts") or {}).items()}
    brief = str(options.get("brief") or "")

    generation.status = GenerationStatus.RUNNING.value
    generation = await close(session, generation)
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
    generation = await close(session, generation)
    return await finish_run(
        session,
        generation,
        result,
        extra={"task": generation.task, "mode": mode, "lang": generation.lang},
    )


def advice_result(result: dict[str, Any]) -> AdviceResult:
    """A blog assist's answer as the generic advice (lot 6): a correction
    becomes a suggestion whose ``text`` is the replacement."""
    return AdviceResult(
        mode="advise",
        kind=str(result.get("mode") or ""),
        lang=str(result.get("lang") or default_locale()),
        fields=dict(result.get("fields") or {}),
        suggestions=[
            AdviceSuggestion(
                text=str(item.get("replacement") or ""),
                reason=str(item.get("reason") or ""),
                field=item.get("field"),
                original=item.get("original"),
                found=bool(item.get("found", True)),
            )
            for item in result.get("suggestions") or []
        ],
        warnings=[DraftWarning.model_validate(w) for w in result.get("warnings") or []],
        missing_facts=list(result.get("missing_facts") or []),
        notes=list(result.get("notes") or []),
    )


# --------------------------------------------------------------------------
# The adapter


class BlogPostAdapter(BaseAdapter):
    """Advice only: the answer goes back to the form, never to the article.
    The editorial roles may ask for it on an article they may edit."""

    entity_type = "blog_post"
    task = ""
    advise_task = AiTask.BLOG_ASSIST.value
    modes = ("advise",)
    advice_kinds = (
        "outline",
        "summary",
        "proofread",
        "translate",
        "image_plan",
        "image_check",
    )
    # Lot 6, step 3: a placement plan and the check before publishing, on
    # an article the person may edit (the same roles).
    image_kinds = ("image_plan", "image_check")
    pickable_media_kinds = ("blog",)
    fields = BLOG_FIELD_SPECS
    translation_fields = BLOG_POST_FIELDS
    translation_html = ("body_html",)
    not_found_code = "blog.post.not_found"
    not_found_message = "Article not found."
    model = BlogPost

    def can_request(self, user: Any, mode: str = "fill") -> bool:
        if superuser(user):
            return True
        return mode == "advise" and getattr(user, "staff_role", None) in (
            EDITORIAL_ROLES
        )

    def check_entity_access(self, user: Any, entity: Any) -> None:
        if not blog_service.can_edit(user, entity):
            raise _forbidden()

    def images(self, entity: Any) -> list[EntityImage]:
        """The cover, then the images of the text."""
        return gather(
            from_media(entity.cover_media_id, "cover"), html_images(entity.body_html)
        )

    async def labels(
        self, session: AsyncSession, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, str]:
        rows = (
            await session.exec(
                select(col(BlogPost.id), col(BlogPost.title)).where(
                    col(BlogPost.id).in_(ids)
                )
            )
        ).all()
        return dict(rows)

    async def sheet(
        self, session: AsyncSession, entity: Any, *, human_facts: str | None = None
    ) -> FactSheet:
        del human_facts
        return await blog_sheet(session, entity)

    async def request_advice(
        self, session: AsyncSession, ask: Any, actor: User
    ) -> AiGeneration:
        return await request_blog_assist(session, ask, actor)

    async def run_advice(
        self, session: AsyncSession, generation: AiGeneration
    ) -> AiGeneration:
        return await run_blog_assist(session, generation)

    def advice_result(self, result: dict[str, Any]) -> AdviceResult:
        return advice_result(result)

    async def preview_advice(
        self, session: AsyncSession, ask: Any, actor: User, model: str
    ) -> tuple[FactSheet, Decimal, tuple[int, int]]:
        """The sheet and the estimate of an advice, without journaling."""
        post = await _load_checked(session, ask, actor)
        texts, brief, mode = _texts_and_brief(ask)
        kind = (ask.context.get("kind") or post.kind or "").strip() or post.kind
        sheet = await blog_sheet(session, post, kind=kind)
        return sheet, _estimate(model, mode, texts, brief), _tokens(mode, texts, brief)

    async def load_source(
        self, session: AsyncSession, entity: Any, lang: str
    ) -> TranslationSource:
        texts = _texts_of(entity, BLOG_POST_FIELDS)
        current = translated_values(entity.translations, BLOG_POST_FIELDS, lang)
        rows = (
            await session.exec(
                select(BlogPostProduct)
                .where(col(BlogPostProduct.post_id) == entity.id)
                .order_by(col(BlogPostProduct.position))
            )
        ).all()
        names: list[str | None] = [await _brand_name(session, entity.brand_id)]
        product_rows: dict[uuid.UUID, BlogPostProduct] = {}
        for row in rows:
            product_rows[row.product_id] = row
            label = (row.label or "").strip()
            if not label:
                continue
            key = f"{PRODUCT_LABEL_PREFIX}{row.product_id}"
            texts[key] = label
            done = translated_values(row.translations, BLOG_POST_PRODUCT_FIELDS, lang)
            if done.get("label"):
                current[key] = done["label"]
        if product_rows:
            products = (
                await session.exec(
                    select(Product).where(col(Product.id).in_(list(product_rows)))
                )
            ).all()
            for product in products:
                names.extend([product.manufacturer, product.vendor_part_number])
        return TranslationSource(
            entity_type=self.entity_type,
            entity=entity,
            lang=lang,
            texts=texts,
            glossary=glossary_of(*names, texts=texts),
            current=current,
            label=entity.title,
            product_rows=product_rows,
        )

    async def write_translation(
        self,
        session: AsyncSession,
        source: TranslationSource,
        kept: dict[str, Any],
        actor: User,
    ) -> None:
        entity, lang = source.entity, source.lang
        own, complete = own_texts(source, kept)
        entity.translations = clean_translations(
            clean_html_translations(
                _merged_entry(entity.translations, lang, own, complete=complete),
                self.translation_html,
            ),
            previous=entity.translations,
            source_values={f: getattr(entity, f) for f in BLOG_POST_FIELDS},
            fields=BLOG_POST_FIELDS,
        )
        entity.modify_by_id = actor.id
        for key, text in kept.items():
            if not key.startswith(PRODUCT_LABEL_PREFIX):
                continue
            row = source.product_rows.get(
                uuid.UUID(key.removeprefix(PRODUCT_LABEL_PREFIX))
            )
            if row is None:
                continue
            row.translations = clean_translations(
                _merged_entry(row.translations, lang, {"label": text}),
                previous=row.translations,
                source_values={"label": row.label},
                fields=BLOG_POST_PRODUCT_FIELDS,
            )
            session.add(row)
        session.add(entity)
        await session.commit()


__all__ = [
    "BlogPostAdapter",
    "advice_result",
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
