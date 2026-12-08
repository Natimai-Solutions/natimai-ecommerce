"""The image help (lot 6, step 3): Claude reads the shop's images and
advises; it never creates nor changes one.

Two journal tasks, whatever the content type:

- ``image_alt`` (a fill): the alternative text of one image, in French and
  in English, from the image itself. One generation gives a ``write`` draft
  (the French ``alt``) and a ``translate`` draft (the English one, which
  translates that French proposal) on the entity — a media of the library,
  or a homepage section whose image it is. **The only image output that
  becomes data, and only once a person accepts it** (:mod:`.apply`, the
  entity's own save path).
- ``image_advice`` (an advice): what a product sheet's images lack
  (``sheet_images``), a placement plan for a page (``image_plan``), the
  check of an image before publishing (``image_check``, never blocking), or
  the alternative text as suggestions to copy (``alt``, for the editorial
  roles). The answer is an ``AdviceResult`` kept on the generation only.

Facts computed by the server, never by the model: the stored size of each
image (« petite » below :data:`~.images.SMALL_WIDTH`), the count of the
external images not sent, a single photo. The journal keeps, per image, its
id, size as sent, tokens and digest — never its bytes — and the form's
texts as a digest once the call is done.
"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import update as sa_update
from sqlmodel import col
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.errors import AppError
from app.core.i18n import default_locale
from app.features.ai_writing import client, costs, images, prompts
from app.features.ai_writing.facts import FactSheet, add_shop_instructions, neutralise
from app.features.ai_writing.models import (
    AiDraft,
    AiGeneration,
    DraftStatus,
    FieldState,
    GenerationStatus,
)
from app.features.ai_writing.prompts_images import image_user_turn
from app.features.ai_writing.prompts_texts import champs
from app.features.ai_writing.registry import (
    IMAGE_ADVICE_TASK,
    IMAGE_ALT_TASK,
    BaseAdapter,
    FieldSpec,
    find_adapter,
)
from app.features.ai_writing.schemas import (
    BLOG_BODY_MAX,
    AdviceResult,
    AdviceSuggestion,
    AltCopy,
    DraftWarning,
    ImageAdviceCopy,
)
from app.features.ai_writing.validate import Issue, check_field
from app.features.user.models.user import User

logger = logging.getLogger(__name__)

#: The alternative text's column (``media_assets.alt``, ``homepage_blocks.alt``).
ALT_SPEC = FieldSpec("alt", 255, single_line=True)
#: Characters of an alternative text advised (screen readers).
ALT_ADVISED = 125
#: Suggestions of an advice on images kept, at most.
SUGGESTIONS_MAX = 12
#: Text tokens of a request beyond its facts and texts, and its answer.
BASE_INPUT_TOKENS = 2_500
ALT_OUTPUT_TOKENS = 1_500
ADVICE_OUTPUT_TOKENS = 4_000
#: An alternative text is a simple task (decision 10 of §16).
ALT_EFFORT = "low"

_ALT_PREFIX = re.compile(
    r"^\s*(?:(?:une?|l'|l’|an?|the)\s*)?"
    r"(?:image|photo|photographie|illustration|picture|visuel)\s+(?:de|d'|d’|du|des|of)\b",
    re.IGNORECASE,
)


def purpose_of(task: str, kind: str | None) -> str:
    """How large the images are sent: ``alt``, ``check`` or ``advice``."""
    if task == IMAGE_ALT_TASK or kind == "alt":
        return "alt"
    if kind == "image_check":
        return "check"
    return "advice"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def check_alt(text: str, sheet: FactSheet, *, lang: str = "fr") -> list[Issue]:
    """The issues of a proposed alternative text: the shared checker (a
    price, a contact, a length: blocking), « image de » at the start, longer
    than advised."""
    issues = check_field("alt", text, sheet, lang=lang, spec=ALT_SPEC)
    if _ALT_PREFIX.search(text):
        issues.append(Issue("alt", "alt_prefix", False, None))
    if len(text) > ALT_ADVISED:
        issues.append(Issue("alt", "alt_long", False, str(ALT_ADVISED)))
    return issues


def assist_texts(
    adapter: BaseAdapter, sent: dict[str, str], entity: Any
) -> dict[str, str]:
    """The texts a placement plan reads: the form's (saved or not), the
    stored ones when the form sent none; the type's fields only, capped."""
    names = adapter.field_names
    texts = {
        k: str(v).strip()[:BLOG_BODY_MAX]
        for k, v in sent.items()
        if k in names and str(v or "").strip()
    }
    if not texts:
        for name in names:
            value = getattr(entity, name, None)
            if isinstance(value, str) and value.strip():
                texts[name] = value.strip()[:BLOG_BODY_MAX]
    return {k: texts[k] for k in names if k in texts}


def image_facts(selection: images.Selection, kind: str) -> list[str]:
    """What the server knows of the images (sizes, the external ones), as
    lines for ``<faits_images>``."""
    lines = []
    for chosen in selection.chosen:
        asset = chosen.asset
        size = f"{asset.width} × {asset.height} px"
        small = " (petite)" if asset.width < images.SMALL_WIDTH else ""
        lines.append(f"{chosen.ref} [{chosen.role}] taille enregistrée : {size}{small}")
    if selection.external:
        lines.append(
            "Images externes (fournisseur, Icecat) non analysées : "
            f"{selection.external}"
        )
    if kind == "sheet_images":
        lines.append(
            "Nombre d'images de la fiche : "
            f"{len(selection.candidates) + selection.external}"
        )
    return lines


def server_warnings(selection: images.Selection, kind: str) -> list[Issue]:
    """The findings computed without the model (codes the admin
    translates)."""
    issues: list[Issue] = []
    for chosen in selection.chosen:
        asset = chosen.asset
        if asset.width < images.SMALL_WIDTH:
            issues.append(
                Issue(
                    f"image:{asset.id}",
                    "image_small",
                    False,
                    f"{asset.width}×{asset.height}",
                )
            )
    if selection.external:
        issues.append(
            Issue("_images", "images_external", False, str(selection.external))
        )
    if kind == "sheet_images" and len(selection.candidates) + selection.external == 1:
        issues.append(Issue("_images", "single_photo", False, None))
    return issues


# --------------------------------------------------------------------------
# Request


async def _inputs(
    session: AsyncSession, ask: Any, actor: User
) -> tuple[Any, images.Selection, FactSheet, dict[str, str], str]:
    """Load and check the entity, choose the images, build the sheet."""
    from app.features.ai_writing.run import field_not_allowed

    adapter: BaseAdapter = ask.adapter
    entity = await adapter.load(session, ask.entity_id)
    if entity is None:
        raise adapter.not_found(ask.entity_id)
    adapter.check_entity_access(actor, entity)
    kind = str(ask.advice_kind or "") if ask.task == IMAGE_ADVICE_TASK else "alt"
    purpose = purpose_of(ask.task, kind)
    if ask.task == IMAGE_ALT_TASK:
        field = adapter.alt_field or ""
        if field not in adapter.entity_fields(entity):
            raise field_not_allowed(adapter.entity_type, field)
    selection = await images.choose(
        session,
        adapter,
        entity,
        ask.image_ids,
        purpose,
        user=actor,
        pickable=kind == "image_plan",
    )
    try:
        sheet = await adapter.sheet(session, entity, human_facts=ask.human_facts)
    except LookupError as exc:
        raise adapter.not_found(ask.entity_id) from exc
    texts = assist_texts(adapter, ask.texts, entity) if kind == "image_plan" else {}
    return entity, selection, sheet, texts, kind


def _estimate(
    model: str,
    kind: str,
    sheet: FactSheet,
    texts: dict[str, str],
    sel: images.Selection,
) -> tuple[Decimal, int, int, int]:
    """``(dollars, text input, output, image tokens)`` reserved."""
    size = len(sheet.render()) + len(sheet.render_human())
    size += sum(len(v) for v in texts.values())
    read = BASE_INPUT_TOKENS + size // 3
    written = ALT_OUTPUT_TOKENS if kind == "alt" else ADVICE_OUTPUT_TOKENS
    image_tokens = costs.images_estimate([(c.width, c.height) for c in sel.chosen])
    estimated = costs.estimate(
        model, input_tokens=read, output_tokens=written, image_tokens=image_tokens
    )
    return estimated, read, written, image_tokens


async def request_image(session: AsyncSession, ask: Any, actor: User) -> AiGeneration:
    """Check, choose the images, reserve the budget (images counted), record
    the generation and queue it."""
    from app.features.ai_writing.run import (
        ensure_no_other_draft,
        interactive_model,
        reserve_and_enqueue,
    )

    adapter: BaseAdapter = ask.adapter
    _entity, selection, sheet, texts, kind = await _inputs(session, ask, actor)
    if ask.task == IMAGE_ALT_TASK:
        # An alternative text replaces the open drafts of the entity (its
        # text and its translation): not one waiting on other fields.
        alt = [adapter.alt_field or "alt"]
        await ensure_no_other_draft(
            session, adapter.entity_type, ask.entity_id, alt, lang=default_locale()
        )
        await ensure_no_other_draft(
            session, adapter.entity_type, ask.entity_id, alt, kind="translate"
        )
    model, effort = await interactive_model(session)
    estimated, read, _written, image_tokens = _estimate(
        model, kind, sheet, texts, selection
    )
    options: dict[str, Any] = {
        "kind": kind,
        "purpose": purpose_of(ask.task, kind),
        "images": [c.describe() for c in selection.chosen],
        "images_external": selection.external,
        "image_tokens_estimate": image_tokens,
        "input_tokens_estimate": read + image_tokens,
    }
    if ask.task == IMAGE_ALT_TASK:
        options["fields"] = [adapter.alt_field]
    if texts:
        # Until it runs, then their digest only (``drop_form_texts``,
        # whatever the outcome).
        options["texts"] = texts
        options["texts_private"] = True
    generation = AiGeneration(
        task=ask.task,
        entity_type=adapter.entity_type,
        entity_id=ask.entity_id,
        lang=default_locale(),
        mode="interactive",
        model_requested=model,
        effort=ALT_EFFORT if kind == "alt" else effort,
        prompt_version=prompts.VERSION_BY_TASK[ask.task],
        facts_digest=sheet.digest,
        instructions=(ask.instructions or "").strip()[:1000] or None,
        human_facts=(ask.human_facts or "").strip() or None,
        options=options,
        requested_by_id=actor.id,
        estimated_usd=estimated,
    )
    return await reserve_and_enqueue(session, generation)


async def preview_image(
    session: AsyncSession, ask: Any, actor: User, model: str, base_url: str
) -> dict[str, Any]:
    """What an image request would send and cost (the fields of
    ``AiPreview``): the entity's library images, those retained, their size
    as sent and their tokens. No call, no journal."""
    from app.features.media.models import MediaAsset
    from app.features.media.service import to_public

    _entity, selection, sheet, texts, kind = await _inputs(session, ask, actor)
    estimated, read, written, image_tokens = _estimate(
        model, kind, sheet, texts, selection
    )
    limit = images.PURPOSE_LONG_SIDE[purpose_of(ask.task, kind)]
    chosen = {c.asset.id: c for c in selection.chosen}
    listed: list[dict[str, Any]] = []
    ids = [c.asset_id for c in selection.candidates if c.asset_id is not None]
    ids += [i for i in chosen if i not in ids]
    roles = {c.asset_id: c.role for c in selection.candidates}
    for asset_id in ids:
        asset = (
            chosen[asset_id].asset
            if asset_id in chosen
            else await session.get(MediaAsset, asset_id)
        )
        if asset is None or not asset.is_active:
            continue
        planned = images.plan_variant(images.registered(asset), limit)
        if planned is None:
            continue
        _v, width, height, _p = planned
        public = to_public(asset, base_url)
        listed.append(
            {
                "id": asset.id,
                "role": roles.get(asset_id) or chosen[asset_id].role,
                "width": width,
                "height": height,
                "tokens": costs.image_tokens(width, height),
                "stored_width": asset.width,
                "alt": asset.alt,
                "thumb_url": public.variants[0].url if public.variants else None,
                "selected": asset_id in chosen,
            }
        )
    return {
        "sheet": sheet,
        "estimated": estimated,
        "input_tokens": read,
        "output_tokens": written,
        "image_tokens": image_tokens,
        "images": listed,
        "images_external": selection.external,
        "missing": [],
    }


# --------------------------------------------------------------------------
# Run (ARQ)


def _alt_suggestions(
    output: AltCopy, sheet: FactSheet
) -> tuple[list[AdviceSuggestion], list[Issue]]:
    suggestions: list[AdviceSuggestion] = []
    issues: list[Issue] = []
    for field, text, lang in (
        ("alt", output.alt_fr.strip(), "fr"),
        ("alt_en", output.alt_en.strip(), "en"),
    ):
        if not text:
            continue
        index = len(suggestions)
        own = [
            Issue(f"suggestion:{index}", i.code, i.blocking, i.detail)
            for i in check_alt(text, sheet, lang=lang)
        ]
        issues.extend(own)
        suggestions.append(
            AdviceSuggestion(
                text=text,
                field=field,
                severity="warning" if any(i.blocking for i in own) else "info",
            )
        )
    if output.decorative:
        issues.append(Issue("_images", "decorative", False, None))
    return suggestions, issues


def advice_outcome(
    kind: str,
    output: AltCopy | ImageAdviceCopy,
    selection: images.Selection,
    sheet: FactSheet,
) -> dict[str, Any]:
    """The answer kept on the generation (an ``AdviceResult``): each
    suggestion tied to its image and checked (a price or a contact blocks
    it from being copied as is), the server's findings first."""
    issues = server_warnings(selection, kind)
    suggestions: list[AdviceSuggestion] = []
    if isinstance(output, AltCopy):
        suggestions, own = _alt_suggestions(output, sheet)
        issues.extend(own)
    else:
        refs = {c.ref: c.asset.id for c in selection.chosen}
        for item in output.suggestions:
            if len(suggestions) >= SUGGESTIONS_MAX:
                break
            text = item.text.strip()
            if not text:
                continue
            index = len(suggestions)
            found: list[Issue] = []
            for issue in check_field("text", text, sheet, spec=FieldSpec("text")):
                if issue.code in {"price", "contact"}:
                    found.append(
                        Issue(
                            f"suggestion:{index}",
                            issue.code,
                            issue.blocking,
                            issue.detail,
                        )
                    )
            issues.extend(found)
            suggestions.append(
                AdviceSuggestion(
                    text=text,
                    reason=item.reason.strip()[:200],
                    where=item.where.strip()[:120] or None,
                    image_id=refs.get(item.image.strip()),
                    severity=(
                        "warning"
                        if item.severity == "warning" or any(i.blocking for i in found)
                        else "info"
                    ),
                    facts=[f for f in item.facts_used if re.fullmatch(r"[FH]\d+", f)][
                        :10
                    ],
                )
            )
    if sheet.suspicious:
        issues.append(Issue("_sheet", "source_suspicious", False, None))
    result = AdviceResult(
        mode="advise",
        kind=kind,
        lang=default_locale(),
        fields={},
        suggestions=suggestions,
        warnings=[DraftWarning.model_validate(i.as_dict()) for i in issues],
        missing_facts=[],
        notes=[n.strip()[:300] for n in output.notes if n and n.strip()][:5],
    )
    return result.model_dump(mode="json")


async def _supersede(
    session: AsyncSession, generation: AiGeneration, kind: str, lang: str
) -> None:
    await session.exec(
        sa_update(AiDraft)
        .where(
            col(AiDraft.entity_type) == generation.entity_type,
            col(AiDraft.entity_id) == generation.entity_id,
            col(AiDraft.lang) == lang,
            col(AiDraft.kind) == kind,
            col(AiDraft.status) == DraftStatus.PROPOSED.value,
        )
        .values(status=DraftStatus.SUPERSEDED.value)
    )


async def record_alt(
    session: AsyncSession,
    generation: AiGeneration,
    adapter: BaseAdapter,
    entity: Any,
    output: AltCopy,
    sheet: FactSheet,
) -> list[AiDraft]:
    """The two drafts of an alternative text (no commit): the French one
    (``write``) and its English translation (``translate``: it translates
    that French proposal, so it is accepted after it, unchanged)."""
    from app.features.ai_writing import translate
    from app.features.ai_writing.validate import check_translation_draft

    field = adapter.alt_field or "alt"
    french = output.alt_fr.strip()
    english = output.alt_en.strip()
    drafts: list[AiDraft] = []
    await _supersede(session, generation, "write", generation.lang)
    warnings = check_alt(french, sheet, lang=generation.lang)
    if output.decorative:
        warnings.append(Issue(field, "decorative", False, None))
    drafts.append(
        AiDraft(
            generation_id=generation.id,
            entity_type=generation.entity_type,
            entity_id=generation.entity_id,
            lang=generation.lang,
            kind="write",
            fields={field: french},
            facts_used={},
            missing_facts=[n.strip()[:300] for n in output.notes if n.strip()][:3],
            warnings=[
                {**i.as_dict(), "field": field if i.field == "alt" else i.field}
                for i in warnings
            ],
            facts_digest=generation.facts_digest or sheet.digest,
            base_values={field: getattr(entity, field, None)},
            field_states={field: FieldState.PROPOSED.value},
            status=DraftStatus.PROPOSED.value,
        )
    )
    try:
        target = translate.target_lang()
    except AppError:
        target = None
    if english and target:
        source = await adapter.load_source(session, entity, target)
        source.texts = {**source.texts, field: french}
        await _supersede(session, generation, "translate", target)
        drafts.append(
            AiDraft(
                generation_id=generation.id,
                entity_type=generation.entity_type,
                entity_id=generation.entity_id,
                lang=target,
                kind="translate",
                fields={field: english},
                facts_used={},
                missing_facts=[],
                warnings=[
                    i.as_dict()
                    for i in check_translation_draft(
                        generation.entity_type,
                        {field: english},
                        {field: french},
                        source.glossary,
                        lang=target,
                    )
                ],
                # The French proposal it translates: accepted once that
                # French is saved as proposed.
                facts_digest=source.digest,
                base_values=dict(source.texts),
                field_states={field: FieldState.PROPOSED.value},
                status=DraftStatus.PROPOSED.value,
            )
        )
    for draft in drafts:
        session.add(draft)
    return drafts


async def _fail(
    session: AsyncSession, generation: AiGeneration, code: str
) -> AiGeneration:
    from app.features.ai_writing.run import close, finish_generation

    finish_generation(generation, GenerationStatus.FAILED, error_code=code)
    return await close(session, generation)


async def run_image(session: AsyncSession, generation: AiGeneration) -> AiGeneration:
    """The ARQ side of an image request. Commits; writes drafts (an
    alternative text) or the answer (an advice), never the entity."""
    from app.features.ai_writing.run import (
        close,
        finish_generation,
        finish_run,
    )

    adapter = find_adapter(generation.entity_type)
    options = dict(generation.options or {})
    kind = str(options.get("kind") or "alt")
    entity = (
        await adapter.load(session, generation.entity_id)
        if adapter is not None
        else None
    )
    if adapter is None or entity is None:
        code = adapter.not_found_code if adapter is not None else "ai.task.unsupported"
        return await _fail(session, generation, code)
    generation.status = GenerationStatus.RUNNING.value
    generation = await close(session, generation)
    entity = await adapter.load(session, generation.entity_id)
    if entity is None:
        return await _fail(session, generation, adapter.not_found_code)
    purpose = purpose_of(generation.task, kind)
    try:
        ids = [uuid.UUID(str(i["id"])) for i in options.get("images") or []]
        selection = await images.choose(
            session,
            adapter,
            entity,
            ids,
            purpose,
            pickable=kind == "image_plan",
            user=_PICKER,
        )
        prepared = [await images.prepare(c, purpose) for c in selection.chosen]
        sheet = await adapter.sheet(session, entity, human_facts=generation.human_facts)
        # What the shop's instructions state is a fact of this request (C1).
        add_shop_instructions(sheet, generation.instructions)
    except AppError as exc:
        return await _fail(session, generation, exc.code)
    except (LookupError, ValueError):
        return await _fail(session, generation, adapter.not_found_code)
    texts = {k: str(v) for k, v in dict(options.get("texts") or {}).items()}
    for text in texts.values():
        sheet.index.add(neutralise(text))
    user = images.content_blocks(
        prepared,
        image_user_turn(
            kind,
            facts=sheet.render(),
            image_facts=image_facts(selection, kind),
            human_facts=sheet.render_human(),
            texts=champs(texts, {}) if texts else "",
            instructions=generation.instructions,
        ),
    )
    schema: type[AltCopy] | type[ImageAdviceCopy] = (
        AltCopy if purpose == "alt" else ImageAdviceCopy
    )
    style = str(await runtime_settings.get("ai_style_notes", session) or "")
    result = await client.call_structured(
        system=prompts.system_blocks(
            style, task=IMAGE_ALT_TASK if purpose == "alt" else IMAGE_ADVICE_TASK
        ),
        user=user,
        schema=schema,
        model=generation.model_requested,
        effort=generation.effort or "medium",
    )
    generation.facts_digest = sheet.digest
    seen = result.cost.tokens if result.cost is not None else None
    if seen is not None:
        # Re-check the image token formula against what was billed.
        logger.info(
            "AI image call %s: input tokens estimated %s (images %s), billed %s",
            generation.id,
            options.get("input_tokens_estimate"),
            options.get("image_tokens_estimate"),
            seen.input + seen.cache_read + seen.cache_write,
        )
    output = result.output
    if result.status == "refused":
        finish_generation(generation, GenerationStatus.REFUSED, result=result)
    elif result.status != "succeeded" or not isinstance(output, schema):
        finish_generation(generation, GenerationStatus.FAILED, result=result)
    elif generation.task == IMAGE_ALT_TASK:
        assert isinstance(output, AltCopy)
        if not output.alt_fr.strip():
            finish_generation(
                generation,
                GenerationStatus.FAILED,
                result=result,
                error_code="ai.invalid_output",
            )
        else:
            await record_alt(session, generation, adapter, entity, output, sheet)
            finish_generation(generation, GenerationStatus.SUCCEEDED, result=result)
    else:
        generation.result = advice_outcome(kind, output, selection, sheet)
        finish_generation(generation, GenerationStatus.SUCCEEDED, result=result)
    # The journal keeps the images' digests and sizes, the texts' digests:
    # never the bytes, never the form's texts in clear.
    options["images"] = [p.describe() for p in prepared]
    if seen is not None:
        options["input_tokens_billed"] = seen.input + seen.cache_read + seen.cache_write
    if texts:
        options["texts"] = {
            k: {"sha256": _digest(v), "length": len(v)} for k, v in texts.items()
        }
        options["texts_dropped_at"] = datetime.now(UTC).isoformat()
    generation.options = options
    generation = await close(session, generation)
    return await finish_run(
        session,
        generation,
        result,
        extra={
            "task": generation.task,
            "mode": kind,
            "lang": generation.lang,
            "images": len(prepared),
        },
    )


class _Picker:
    """The worker replays a placement plan's picked images as their
    requester could see them when asking (checked then)."""

    is_superuser = True


_PICKER = _Picker()


__all__ = [
    "ALT_ADVISED",
    "ALT_SPEC",
    "advice_outcome",
    "assist_texts",
    "check_alt",
    "image_facts",
    "preview_image",
    "purpose_of",
    "record_alt",
    "request_image",
    "run_image",
    "server_warnings",
]
