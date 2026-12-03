"""Translations fr → en (lot 4): from the accepted French text only.

**First the French, reviewed; then the English, translated from it.** A
translation draft (``kind=translate``, ``lang=en``) is written from the
entity's French texts as they are when it is asked; their digest is kept on
the draft (``facts_digest``) and the texts themselves in ``base_values``.
Accepting it is refused (409 ``ai.draft.conflict``, ``force`` or not) when
the French changed since: the English would be stamped « up to date » with a
text it does not translate.

Accepting writes ``translations.en`` through the entity's normal save path
(``clean_translations`` with ``_refresh``: a fresh ``_source``, right since
a person reviewed it; HTML cleaned by ``clean_html_translations``). A
partial accept that leaves a French text out keeps the previous ``_source``
(``_keep_source``): the English of that field was not reviewed. Until
then the public ``translations`` column is untouched: a draft is never
published.

Covered: products (with ``features`` and the SEO texts), brand sheets,
« Notre sélection » lines, blog articles and the labels of the products they
cite (``product_label:<product id>`` fields); lot 6: configurations and
their components' notes, categories, pages, homepage sections and SEO,
characteristic labels (asked from their own form; the « Traductions » tab
lists the first four types). ``technical_specifications`` is not (Icecat in
English).
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.content_i18n import (
    BLOG_POST_FIELDS,
    BLOG_POST_PRODUCT_FIELDS,
    BRAND_FIELDS,
    BRAND_HIGHLIGHT_FIELDS,
    KEEP_SOURCE_KEY,
    LIST_FIELDS,
    PRODUCT_FIELDS,
    REFRESH_KEY,
    SOURCE_KEY,
    InvalidTranslations,
    list_items,
    translation_status,
)
from app.core.errors import AppError
from app.core.i18n import default_locale, offered_locales
from app.features.ai_writing import client, costs, prompts
from app.features.ai_writing.facts import references
from app.features.ai_writing.models import (
    AiDraft,
    AiGeneration,
    AiTask,
    DraftStatus,
    FieldState,
    GenerationStatus,
)
from app.features.ai_writing.registry import (
    find_adapter,
    get_adapter,
    translatable_types,
)
from app.features.ai_writing.run import (
    finish_generation,
    finish_run,
    interactive_model,
    load_entity,
    not_found,
    reserve_and_enqueue,
    supersede,
)
from app.features.ai_writing.schemas import TranslationCopy
from app.features.ai_writing.validate import (
    PRODUCT_LABEL_PREFIX,
    check_translation_draft,
    translation_limit,
)
from app.features.blog.models import BlogPost, BlogPostProduct
from app.features.product.models.brand import Brand, BrandHighlight
from app.features.product.models.product import Product
from app.features.user.models.user import User

logger = logging.getLogger(__name__)

#: A translation is a simple task: effort ``low`` (decision §9).
TRANSLATE_EFFORT = "low"
#: Terms of the glossary sent with one request.
GLOSSARY_MAX = 60


def entity_fields(entity_type: str) -> tuple[str, ...]:
    """The translated fields of a content type (its source columns; the
    adapter's ``translation_fields``)."""
    adapter = find_adapter(entity_type)
    return adapter.translation_fields if adapter is not None else ()


def html_fields(entity_type: str) -> tuple[str, ...]:
    """The HTML fields of a translation (cleaned on accept)."""
    adapter = find_adapter(entity_type)
    return adapter.translation_html if adapter is not None else ()


@dataclass
class TranslationSource:
    """The French texts of one entity, and what the translation needs."""

    entity_type: str
    entity: Any
    lang: str
    #: Non-blank French texts, in a fixed order (a list for ``features``;
    #: ``product_label:<id>`` for the products an article cites).
    texts: dict[str, Any]
    #: Terms never translated (brands, models, part numbers).
    glossary: list[str]
    #: The translation in ``lang`` as it is now (same keys).
    current: dict[str, Any]
    label: str = ""
    #: Blog article: its cited-product rows, by product id.
    product_rows: dict[uuid.UUID, BlogPostProduct] = field(default_factory=dict)

    @property
    def digest(self) -> str:
        """Fingerprint of the French texts (field names included)."""
        raw = json.dumps(self.texts, ensure_ascii=False, sort_keys=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    @property
    def limits(self) -> dict[str, int]:
        return {
            f: limit
            for f in self.texts
            if (limit := translation_limit(self.entity_type, f)) is not None
        }


def target_lang(lang: str | None = None) -> str:
    """The language a translation is written in: ``lang`` when given, else
    the first offered language after the shop's. 400 ``ai.task.unsupported``
    for the shop's own language or a language not offered."""
    default = default_locale()
    wanted = (lang or "").strip().lower()
    if not wanted:
        others = [code for code in offered_locales() if code != default]
        wanted = others[0] if others else ""
    if not wanted or wanted == default or wanted not in offered_locales():
        raise AppError(
            code="ai.task.unsupported",
            status_code=400,
            message="This kind of draft is not available yet.",
            details={"task": AiTask.TRANSLATE.value, "lang": wanted or default},
        )
    return wanted


def _value(field_name: str, value: Any) -> Any:
    if field_name in LIST_FIELDS:
        return list_items(value)
    return str(value or "").strip()


def _texts_of(entity: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in fields:
        value = _value(name, getattr(entity, name, None))
        if value:
            out[name] = value
    return out


def _glossary(*terms: str | None, texts: dict[str, Any]) -> list[str]:
    """Brands, models and part numbers (given), then the references found
    in the French (« i5-1335U », « G10 »): copied, never translated."""
    out: list[str] = []
    seen: set[str] = set()

    def add(term: str | None) -> None:
        value = " ".join(str(term or "").split())
        if len(value) < 2 or value.lower() in seen or len(out) >= GLOSSARY_MAX:
            return
        seen.add(value.lower())
        out.append(value[:80])

    for term in terms:
        add(term)
    for value in texts.values():
        for text in value if isinstance(value, list) else [value]:
            for ref in references(str(text)):
                add(ref)
    return out


async def _brand_name(session: AsyncSession, brand_id: Any) -> str | None:
    if brand_id is None:
        return None
    brand = await session.get(Brand, brand_id)
    return brand.name if brand is not None else None


async def load_source(
    session: AsyncSession, entity_type: str, entity: Any, lang: str
) -> TranslationSource:
    """The French texts of ``entity`` and its glossary (the adapter's
    ``load_source``). Raises ``LookupError`` for a « Notre sélection » line
    whose product went."""
    adapter = find_adapter(entity_type)
    if adapter is None or not adapter.translatable:
        raise ValueError(f"not translatable: {entity_type}")
    return await adapter.load_source(session, entity, lang)


def _empty(entity_type: str, entity_id: uuid.UUID) -> AppError:
    return AppError(
        code="ai.translation.empty",
        status_code=400,
        message="Nothing to translate: the text in the shop's language is empty.",
        details={"entity_type": entity_type, "entity_id": str(entity_id)},
    )


def _check_type(entity_type: str) -> None:
    adapter = find_adapter(entity_type)
    if adapter is None or not adapter.translatable:
        raise AppError(
            code="ai.task.unsupported",
            status_code=400,
            message="This kind of draft is not available yet.",
            details={"task": AiTask.TRANSLATE.value, "lang": entity_type},
        )


async def request_translation(
    session: AsyncSession,
    entity_type: str,
    entity_id: uuid.UUID,
    actor: User,
    *,
    lang: str | None = None,
    instructions: str | None = None,
) -> AiGeneration:
    """Reserve the budget, record a translation and queue it (effort ``low``,
    the one-by-one model)."""
    _check_type(entity_type)
    target = target_lang(lang)
    entity = await load_entity(session, entity_type, entity_id)
    if entity is None:
        raise not_found(entity_type, entity_id)
    get_adapter(entity_type).check_translate(entity)
    try:
        source = await load_source(session, entity_type, entity, target)
    except LookupError as exc:
        raise not_found(entity_type, entity_id) from exc
    if not source.texts:
        raise _empty(entity_type, entity_id)
    model, _effort = await interactive_model(session)
    generation = AiGeneration(
        task=AiTask.TRANSLATE.value,
        entity_type=entity_type,
        entity_id=entity_id,
        lang=target,
        mode="interactive",
        model_requested=model,
        effort=TRANSLATE_EFFORT,
        prompt_version=prompts.TRANSLATE_PROMPT_VERSION,
        facts_digest=source.digest,
        instructions=(instructions or "").strip() or None,
        requested_by_id=actor.id,
        estimated_usd=costs.translation_estimate(model, batch=False),
    )
    return await reserve_and_enqueue(session, generation)


def user_turn(source: TranslationSource, instructions: str | None = None) -> str:
    return prompts.translate_user_turn(
        source.texts,
        glossary=source.glossary,
        limits=source.limits,
        lang=source.lang,
        instructions=instructions,
    )


async def system_blocks(session: AsyncSession) -> list[dict[str, Any]]:
    style = str(await runtime_settings.get("ai_style_notes", session) or "")
    return prompts.system_blocks(style, task=AiTask.TRANSLATE.value)


async def record_translation(
    session: AsyncSession,
    generation: AiGeneration,
    result: client.CallResult,
    source: TranslationSource,
) -> AiDraft | None:
    """Close ``generation`` with ``result`` and, on success, add its
    translation draft, the active one becoming ``superseded`` (no commit).
    A refused, failed or empty call leaves the draft awaiting review as it
    is."""
    if result.status == "refused":
        finish_generation(generation, GenerationStatus.REFUSED, result=result)
        return None
    output = result.output
    if result.status != "succeeded" or not isinstance(output, TranslationCopy):
        finish_generation(generation, GenerationStatus.FAILED, result=result)
        return None
    fields = output.draft_fields(source.texts, LIST_FIELDS)
    if not fields:
        # Nothing usable came back: paid, nothing to review.
        finish_generation(
            generation,
            GenerationStatus.FAILED,
            result=result,
            error_code="ai.invalid_output",
        )
        return None
    await supersede(session, generation, "translate")
    draft = AiDraft(
        generation_id=generation.id,
        entity_type=generation.entity_type,
        entity_id=generation.entity_id,
        lang=generation.lang,
        kind="translate",
        fields=fields,
        facts_used={},
        missing_facts=[n.strip() for n in output.notes if n.strip()][:20],
        warnings=[
            i.as_dict()
            for i in check_translation_draft(
                generation.entity_type,
                fields,
                source.texts,
                source.glossary,
                lang=generation.lang,
            )
        ],
        # The French it translates: accepting is refused once it changed.
        facts_digest=generation.facts_digest or source.digest,
        base_values=dict(source.texts),
        field_states=dict.fromkeys(fields, FieldState.PROPOSED.value),
        status=DraftStatus.PROPOSED.value,
    )
    session.add(draft)
    finish_generation(generation, GenerationStatus.SUCCEEDED, result=result)
    return draft


async def run_translation(
    session: AsyncSession, generation: AiGeneration
) -> AiGeneration:
    """The ARQ side of a one-by-one translation (the module is checked by
    :func:`~app.features.ai_writing.run.run_generation`). Commits."""
    entity = await load_entity(session, generation.entity_type, generation.entity_id)
    source: TranslationSource | None = None
    if entity is not None:
        try:
            source = await load_source(
                session, generation.entity_type, entity, generation.lang
            )
        except LookupError:
            source = None
    if source is None:
        finish_generation(
            generation,
            GenerationStatus.FAILED,
            error_code=not_found(generation.entity_type, generation.entity_id).code,
        )
        session.add(generation)
        await session.commit()
        await session.refresh(generation)
        return generation
    if not source.texts:
        finish_generation(
            generation, GenerationStatus.FAILED, error_code="ai.translation.empty"
        )
        session.add(generation)
        await session.commit()
        await session.refresh(generation)
        return generation

    generation.status = GenerationStatus.RUNNING.value
    # The French of now (it may have changed since the request).
    generation.facts_digest = source.digest
    session.add(generation)
    await session.commit()
    await session.refresh(generation)

    result = await client.call_structured(
        system=await system_blocks(session),
        user=user_turn(source, generation.instructions),
        schema=TranslationCopy,
        model=generation.model_requested,
        effort=generation.effort or TRANSLATE_EFFORT,
    )
    await record_translation(session, generation, result, source)
    session.add(generation)
    await session.commit()
    await session.refresh(generation)
    return await finish_run(
        session,
        generation,
        result,
        extra={"task": generation.task, "lang": generation.lang},
    )


# --------------------------------------------------------------------------
# Writing an accepted translation (the normal save path of each entity)


def _merged_entry(
    translations: dict[str, Any] | None,
    lang: str,
    kept: dict[str, Any],
    *,
    complete: bool = True,
) -> dict[str, Any]:
    """Every language as it is, ``lang`` with the kept texts over its
    current ones and the refresh flag (a person reviewed it). When the kept
    texts do not cover every French text (``complete=False``), the entry
    keeps its previous ``_source`` instead: the fields left out were not
    reviewed, so a stale translation stays stale."""
    incoming: dict[str, Any] = {
        code: dict(entry)
        for code, entry in (translations or {}).items()
        if isinstance(entry, dict)
    }
    entry = {k: v for k, v in (incoming.get(lang) or {}).items() if k != SOURCE_KEY}
    entry.update(kept)
    entry[REFRESH_KEY if complete else KEEP_SOURCE_KEY] = True
    incoming[lang] = entry
    return incoming


def _invalid(exc: InvalidTranslations) -> AppError:
    return AppError(
        code="content.translations.invalid",
        status_code=400,
        message="Invalid translations.",
        details={"field": "translations", "problem": str(exc)},
    )


def own_texts(
    source: TranslationSource, kept: dict[str, Any]
) -> tuple[dict[str, Any], bool]:
    """The kept texts of the entity itself (a blog article's cited-product
    labels aside), and whether they cover every French text: fresh only
    then — a field left out keeps its old English, which may translate an
    older French."""
    own = {k: v for k, v in kept.items() if not k.startswith(PRODUCT_LABEL_PREFIX)}
    complete = all(
        k in own for k in source.texts if not k.startswith(PRODUCT_LABEL_PREFIX)
    )
    return own, complete


async def write_translation(
    session: AsyncSession,
    source: TranslationSource,
    kept: dict[str, Any],
    actor: User,
) -> None:
    """Write the kept translated texts into ``translations[lang]`` of the
    entity, through its own save rules (fresh ``_source``; the adapter's
    ``write_translation``). Commits."""
    adapter = find_adapter(source.entity_type)
    if adapter is None or not adapter.translatable:
        raise ValueError(f"not translatable: {source.entity_type}")
    try:
        await adapter.write_translation(session, source, kept, actor)
    except InvalidTranslations as exc:
        raise _invalid(exc) from exc


# --------------------------------------------------------------------------
# After a French text is accepted


async def queue_after_accept(
    session: AsyncSession, draft: AiDraft, actor: User
) -> tuple[uuid.UUID | None, str | None]:
    """Queue the translation of the entity whose French text was just
    accepted (« proposer aussi l'anglais »). Never raises: returns
    ``(generation id, None)`` or ``(None, error code)``."""
    if draft.kind != "write" or draft.entity_type not in translatable_types():
        return None, None
    entity_type, entity_id = draft.entity_type, draft.entity_id
    try:
        generation = await request_translation(session, entity_type, entity_id, actor)
    except AppError as exc:
        await session.rollback()
        return None, exc.code
    return generation.id, None


# --------------------------------------------------------------------------
# What is left to translate (the « Traductions » tab)


#: The types the « Traductions » tab lists (lots 1-5). The texts of lot 6
#: (configurations, pages…) are translated from their own form.
TODO_TYPES: tuple[str, ...] = ("product", "brand", "brand_highlight", "blog_post")


@dataclass
class Todo:
    entity_type: str
    entity_id: uuid.UUID
    label: str
    status: str


def _status(entity: Any, fields: tuple[str, ...], lang: str) -> str | None:
    """``missing`` / ``stale``, ``None`` when up to date or when there is
    nothing in the shop's language to translate."""
    if not _texts_of(entity, fields):
        return None
    state = translation_status(
        entity.translations,
        {f: getattr(entity, f, None) for f in fields},
        fields,
        locales=[lang],
    ).get(lang)
    return None if state in (None, "ok") else state


async def translation_todos(
    session: AsyncSession, lang: str, entity_type: str | None = None
) -> list[Todo]:
    """Every text whose translation in ``lang`` is missing or stale, by
    type (products: active parents on sale only, as the batches)."""
    from app.features.ai_writing.selection import BatchSelection, selection_conditions

    todos: list[Todo] = []
    types = [entity_type] if entity_type else list(TODO_TYPES)

    def add(kind: str, entity: Any, fields: tuple[str, ...], label: str) -> None:
        state = _status(entity, fields, lang)
        if state is not None:
            todos.append(Todo(kind, entity.id, label, state))

    if "product" in types:
        conditions = selection_conditions(BatchSelection())
        for product in (
            await session.exec(
                select(Product).where(*conditions).order_by(col(Product.name))
            )
        ).all():
            add("product", product, PRODUCT_FIELDS, product.name)
    if "brand" in types:
        for brand in (
            await session.exec(select(Brand).order_by(col(Brand.name)))
        ).all():
            add("brand", brand, BRAND_FIELDS, brand.name)
    if "brand_highlight" in types:
        rows = (
            await session.exec(
                select(BrandHighlight, Product.name, Brand.name)
                .join(Product, col(Product.id) == col(BrandHighlight.product_id))
                .join(Brand, col(Brand.id) == col(BrandHighlight.brand_id))
                .order_by(col(Brand.name), col(BrandHighlight.position))
            )
        ).all()
        for line, product_name, brand_name in rows:
            add(
                "brand_highlight",
                line,
                BRAND_HIGHLIGHT_FIELDS,
                f"{brand_name} · {product_name}",
            )
    if "blog_post" in types:
        posts = (
            await session.exec(select(BlogPost).order_by(col(BlogPost.title)))
        ).all()
        labels: dict[uuid.UUID, list[BlogPostProduct]] = {}
        if posts:
            for cited in (
                await session.exec(
                    select(BlogPostProduct).where(
                        col(BlogPostProduct.post_id).in_([p.id for p in posts])
                    )
                )
            ).all():
                labels.setdefault(cited.post_id, []).append(cited)
        for post in posts:
            state = _status(post, BLOG_POST_FIELDS, lang)
            if state is None:
                for cited in labels.get(post.id, []):
                    if _status(cited, BLOG_POST_PRODUCT_FIELDS, lang):
                        state = "stale"
                        break
            if state is not None:
                todos.append(Todo("blog_post", post.id, post.title, state))
    return todos


__all__ = [
    "entity_fields",
    "html_fields",
    "own_texts",
    "TRANSLATE_EFFORT",
    "TODO_TYPES",
    "Todo",
    "TranslationSource",
    "load_source",
    "queue_after_accept",
    "record_translation",
    "request_translation",
    "run_translation",
    "system_blocks",
    "target_lang",
    "translation_todos",
    "user_turn",
    "write_translation",
]
