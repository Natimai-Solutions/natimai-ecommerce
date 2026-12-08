"""Asking for a draft and writing it.

:func:`request_generation` (the API) checks the data, reserves the budget,
records the generation and queues it; :func:`ai_generate_task` (ARQ) builds
the fact sheet, calls the model, checks the answer, writes the draft (the
previous active one becomes ``superseded``), records the cost and releases
the reservation. A Claude call with thinking takes 20 to 60 s: it does not
fit in an HTTP request (proxy, uvicorn and axios timeouts), and a paid call
is never lost with a dropped connection.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import update as sa_update
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.errors import AppError
from app.core.i18n import default_locale
from app.core.operator_messages import alert
from app.features.ai_writing import budget, client, costs, prompts, web_research
from app.features.ai_writing.facts import (
    FactSheet,
    add_shop_instructions,
    provided_by_shop,
)
from app.features.ai_writing.models import (
    AiDraft,
    AiGeneration,
    AiTask,
    DraftStatus,
    FieldState,
    GenerationStatus,
)
from app.features.ai_writing.registry import (
    IMAGE_ADVICE_TASK,
    IMAGE_ALT_TASK,
    IMAGE_TASKS,
    BaseAdapter,
    find_adapter,
    get_adapter,
)
from app.features.ai_writing.schemas import GenerationCreate
from app.features.ai_writing.validate import check_draft
from app.features.system import audit
from app.features.system.modules import module_enabled
from app.features.user.models.user import User

logger = logging.getLogger(__name__)

TASK_NAME = "ai_generate_task"


async def _setting(key: str, session: AsyncSession) -> Any:
    return await runtime_settings.get(key, session)


async def interactive_model(session: AsyncSession) -> tuple[str, str]:
    """``(model, effort)`` of a one-by-one draft (settings)."""
    model = str(await _setting("ai_model", session) or "claude-opus-5-5")
    effort = str(await _setting("ai_effort", session) or "medium")
    return model, effort


def thin_data(sheet: FactSheet, min_facts: int) -> bool:
    """Too little to write from, so nothing is sent unless forced (the rule
    of the sheet's content type: :meth:`BaseAdapter.thin_data`)."""
    adapter = find_adapter(sheet.kind)
    return adapter.thin_data(sheet, min_facts) if adapter is not None else False


async def load_entity(
    session: AsyncSession, entity_type: str, entity_id: uuid.UUID
) -> Any | None:
    """The entity a draft is about (``None``: gone, or an unknown type)."""
    adapter = find_adapter(entity_type)
    return await adapter.load(session, entity_id) if adapter is not None else None


def not_found(entity_type: str, entity_id: uuid.UUID) -> AppError:
    adapter = find_adapter(entity_type) or get_adapter("product")
    return adapter.not_found(entity_id)


async def load_sheet(
    session: AsyncSession,
    entity_type: str,
    entity: Any,
    *,
    human_facts: str | None = None,
    options: dict[str, Any] | None = None,
    instructions: str | None = None,
) -> FactSheet:
    """The fact sheet of an entity (the ``H`` lines typed for one request
    included, the shop's instructions of that request as ``C1``, and the
    ``W`` lines its generation read on the brand's website: ``options`` of
    that generation)."""
    sheet = await get_adapter(entity_type).sheet(
        session, entity, human_facts=human_facts
    )
    add_shop_instructions(sheet, instructions)
    return web_research.add_web_facts(sheet, web_research.stored_web_facts(options))


async def web_plan(
    session: AsyncSession, adapter: BaseAdapter, entity: Any
) -> tuple[str, str, str] | None:
    """``(url, domain, model)`` when a fill of ``entity`` reads its official
    website first (setting ``ai_web_research``, a website on the entity)."""
    from app.features.product.services.brand_update import website_domain

    url = adapter.web_url(entity)
    domain = website_domain(url)
    if not url or not domain:
        return None
    if not bool(await _setting("ai_web_research", session)):
        return None
    model = str(await _setting("ai_web_model", session) or "claude-sonnet-5-5")
    return url, domain, model


def _unsupported(task: str, lang: str) -> AppError:
    return AppError(
        code="ai.task.unsupported",
        status_code=400,
        message="This kind of draft is not available yet.",
        details={"task": task, "lang": lang},
    )


@dataclass
class AssistAsk:
    """One request, whatever its payload (the lots 1-5 ``task`` one, the
    blog assist's ``blog`` one, or the generic one of lot 6)."""

    adapter: BaseAdapter
    entity_id: uuid.UUID
    #: ``fill``, ``advise`` or ``translate``.
    mode: str
    task: str
    lang: str | None = None
    advice_kind: str | None = None
    texts: dict[str, str] = field(default_factory=dict)
    context: dict[str, str] = field(default_factory=dict)
    fields: list[str] = field(default_factory=list)
    image_ids: list[uuid.UUID] = field(default_factory=list)
    instructions: str | None = None
    human_facts: str | None = None
    force: bool = False

    @property
    def entity_type(self) -> str:
        return self.adapter.entity_type


def _mode_not_allowed(entity_type: str, mode: str, kind: str | None) -> AppError:
    return AppError(
        code="ai.mode_not_allowed",
        status_code=400,
        message="This kind of help is not available for this content.",
        details={"entity_type": entity_type, "mode": mode, "advice_kind": kind or ""},
    )


def resolve(payload: GenerationCreate) -> AssistAsk:
    """Read a payload against the registry: the content type (422
    ``ai.unknown_content_type``), the mode and advice kind (400
    ``ai.mode_not_allowed``), the fields (400 ``ai.field_not_allowed``), a
    legacy ``task`` that does not match the type (400 ``ai.task.unsupported``).
    The legacy ``blog`` payload becomes ``advice_kind`` + ``texts``."""
    adapter = get_adapter(payload.entity_type)
    lang = (payload.lang or "").lower() or None
    ask = AssistAsk(
        adapter=adapter,
        entity_id=payload.entity_id,
        mode=payload.mode,
        task=adapter.task_for(payload.mode),
        lang=lang,
        advice_kind=payload.advice_kind,
        texts={k: str(v) for k, v in (payload.texts or {}).items()},
        context={k: str(v) for k, v in (payload.context or {}).items()},
        fields=list(dict.fromkeys(payload.fields or [])),
        image_ids=list(payload.image_ids),
        instructions=payload.instructions,
        human_facts=payload.human_facts,
        force=payload.force,
    )
    task = payload.task
    if task == AiTask.TRANSLATE.value:
        if not adapter.translatable:
            raise _unsupported(task, adapter.entity_type)
        ask.mode, ask.task = "translate", task
        return ask
    if task is not None:
        if adapter.advise_task and task == adapter.advise_task:
            if payload.blog is None and payload.advice_kind is None:
                raise _unsupported(task, lang or "")
            ask.mode, ask.task = "advise", task
        elif task != adapter.task or payload.mode != "fill":
            raise _unsupported(task, lang or "")
    if payload.blog is not None:
        blog = payload.blog
        ask.mode, ask.task = "advise", adapter.task_for("advise")
        ask.advice_kind = blog.mode
        ask.texts = blog.texts.model_dump()
        ask.instructions = blog.brief
        ask.context = {
            k: v for k, v in {"audience": blog.audience, "kind": blog.kind}.items() if v
        }
    if ask.mode not in adapter.modes or not ask.task:
        raise _mode_not_allowed(adapter.entity_type, ask.mode, ask.advice_kind)
    if ask.mode == "advise" and ask.advice_kind not in adapter.advice_kinds:
        raise _mode_not_allowed(adapter.entity_type, ask.mode, ask.advice_kind)
    for name in ask.fields:
        if adapter.field(name) is None:
            raise field_not_allowed(adapter.entity_type, name)
    # Lot 6, step 3: the image help. A fill naming images (or of a type
    # always written from its image) is an alternative text; an advice of
    # an image kind looks at images.
    if ask.mode == "fill" and (ask.image_ids or adapter.fill_from_image):
        if not adapter.alt_field:
            raise _mode_not_allowed(adapter.entity_type, ask.mode, "alt")
        if ask.fields and ask.fields != [adapter.alt_field]:
            raise field_not_allowed(adapter.entity_type, ask.fields[0])
        ask.task, ask.fields = IMAGE_ALT_TASK, [adapter.alt_field]
    elif ask.mode == "advise" and ask.advice_kind in adapter.image_kinds:
        ask.task = IMAGE_ADVICE_TASK
    elif ask.image_ids:
        raise _mode_not_allowed(adapter.entity_type, ask.mode, ask.advice_kind)
    return ask


def field_not_allowed(entity_type: str, name: str) -> AppError:
    return AppError(
        code="ai.field_not_allowed",
        status_code=400,
        message="The field “{field}” has no AI help on this content.",
        details={"field": name[:64], "entity_type": entity_type},
    )


def wanted_fields(adapter: BaseAdapter, entity: Any, asked: list[str]) -> list[str]:
    """The fields a fill writes: those asked (a field's own button), each
    one the entity has (400 ``ai.field_not_allowed``), else every field the
    entity has; ``[]`` means all of the type's."""
    own = adapter.entity_fields(entity)
    for name in asked:
        if name not in own:
            raise field_not_allowed(adapter.entity_type, name)
    if asked:
        return list(asked)
    return [] if tuple(own) == adapter.field_names else list(own)


async def request_generation(
    session: AsyncSession, payload: GenerationCreate, actor: User
) -> AiGeneration:
    """Reserve the budget, record the generation and queue it.

    On thin data (the content type's rule) and without ``force``, nothing
    is called: the generation is recorded as ``insufficient_data`` at no
    cost.
    """
    return await request_ask(session, resolve(payload), actor)


async def request_ask(
    session: AsyncSession, ask: AssistAsk, actor: User
) -> AiGeneration:
    adapter = ask.adapter
    if ask.mode == "translate":
        from app.features.ai_writing.translate import request_translation

        return await request_translation(
            session,
            adapter.entity_type,
            ask.entity_id,
            actor,
            lang=ask.lang,
            instructions=ask.instructions,
        )
    if ask.task in IMAGE_TASKS:
        from app.features.ai_writing.image_assist import request_image

        return await request_image(session, ask, actor)
    if ask.mode == "advise":
        return await adapter.request_advice(session, ask, actor)
    lang = ask.lang or default_locale()
    if lang != default_locale():
        # Drafts are written in the shop's language; translations come from
        # the accepted French (``task=translate``).
        raise _unsupported(ask.task, lang)
    entity = await adapter.load(session, ask.entity_id)
    if entity is None:
        raise adapter.not_found(ask.entity_id)
    adapter.check_fill(entity)
    fields = wanted_fields(adapter, entity, ask.fields)
    if fields:
        # A field's own button: a draft waiting on other fields is not
        # silently replaced by this one.
        await ensure_no_other_draft(
            session, adapter.entity_type, ask.entity_id, fields, lang=lang
        )
    sheet = await adapter.sheet(session, entity, human_facts=ask.human_facts)
    model, effort = await interactive_model(session)
    generation = AiGeneration(
        task=adapter.task,
        entity_type=adapter.entity_type,
        entity_id=ask.entity_id,
        lang=lang,
        mode="interactive",
        model_requested=model,
        effort=effort,
        prompt_version=adapter.prompt_version,
        facts_digest=sheet.digest,
        instructions=(ask.instructions or "").strip() or None,
        human_facts=(ask.human_facts or "").strip() or None,
        forced=ask.force,
        # A field's own button: only these fields are kept.
        options={FIELDS_OPTION: fields} if fields else None,
        requested_by_id=actor.id,
    )
    min_facts = int(await _setting("ai_min_facts", session) or 0)
    if adapter.thin_data(sheet, min_facts) and not ask.force:
        generation.status = GenerationStatus.INSUFFICIENT_DATA.value
        generation.error_code = "ai.insufficient_data"
        generation.cost_usd = Decimal(0)
        generation.finished_at = datetime.now(UTC)
        session.add(generation)
        await session.commit()
        await session.refresh(generation)
        return generation

    read, written = adapter.estimate_input(sheet)
    generation.estimated_usd = costs.estimate(
        model, input_tokens=read, output_tokens=written
    )
    plan = await web_plan(session, adapter, entity)
    if plan is not None:
        # The site is read first (another call, another model): reserved
        # with the draft.
        url, _domain, web_model = plan
        generation.options = {
            **(generation.options or {}),
            web_research.WEB_URL_OPTION: url,
            web_research.WEB_MODEL_OPTION: web_model,
        }
        generation.estimated_usd += web_research.estimate(web_model)
    return await reserve_and_enqueue(session, generation)


async def reserve_and_enqueue(
    session: AsyncSession, generation: AiGeneration
) -> AiGeneration:
    """Reserve ``generation.estimated_usd`` against the monthly budget (409
    ``ai.budget_exceeded`` beyond it), record the generation and queue it
    (503 ``ai.queue_failed``, reservation released, when Redis is down)."""
    await budget.reserve(session, generation.estimated_usd)
    session.add(generation)
    await session.commit()  # releases the budget lock, reservation visible
    await session.refresh(generation)

    try:
        from app.core.arq_pool import get_redis_pool

        redis = await get_redis_pool()
        await redis.enqueue_job(
            TASK_NAME,
            str(generation.id),
            _job_id=f"ai_gen_{generation.id}",
        )
    except Exception as exc:  # noqa: BLE001 - Redis down: release and say so
        logger.exception("AI generation %s could not be queued", generation.id)
        generation.status = GenerationStatus.FAILED.value
        generation.error_code = "ai.queue_failed"
        generation.cost_usd = Decimal(0)
        generation.finished_at = datetime.now(UTC)
        drop_form_texts(generation)
        # Read before the commit expires the row (no lazy load in async).
        generation_id = generation.id
        session.add(generation)
        await session.commit()
        raise AppError(
            code="ai.queue_failed",
            status_code=503,
            message="The draft could not be queued; try again in a moment.",
            details={"generation_id": str(generation_id)},
        ) from exc
    return generation


#: ``AiGeneration.options`` key of a batch item: the entity's texts when the
#: batch was sent (the draft's ``base_values``).
BASE_VALUES_OPTION = "base_values"
#: ``AiGeneration.options`` key of a fill asked from one field's button: the
#: fields kept (lot 6).
FIELDS_OPTION = "fields"
#: ``AiGeneration.options`` keys of a request carrying the form's texts (an
#: advice of lot 6): ``texts`` until it runs, then their digest only, on
#: every outcome (``drop_form_texts``) when ``texts_private`` is set.
TEXTS_OPTION = "texts"
TEXTS_PRIVATE_OPTION = "texts_private"
TEXTS_DROPPED_OPTION = "texts_dropped_at"


def text_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def drop_form_texts(generation: AiGeneration) -> None:
    """Replace the form's texts of a finished request by their digest and
    length (no commit): the journal never keeps them in clear, whatever
    the outcome (done, failed, cancelled, not queued, crashed). Only for a
    request marked ``texts_private``; idempotent."""
    options = dict(generation.options or {})
    texts = options.get(TEXTS_OPTION)
    if not options.get(TEXTS_PRIVATE_OPTION) or options.get(TEXTS_DROPPED_OPTION):
        return
    if not isinstance(texts, dict) or not texts:
        return
    options[TEXTS_OPTION] = {
        str(k): {"sha256": text_digest(str(v)), "length": len(str(v))}
        for k, v in texts.items()
    }
    options[TEXTS_DROPPED_OPTION] = datetime.now(UTC).isoformat()
    generation.options = options


def other_draft_pending(draft_id: uuid.UUID) -> AppError:
    return AppError(
        code="ai.draft.other_pending",
        status_code=409,
        message=(
            "Another AI proposal on this content, for other fields, is waiting "
            "for review: accept or reject it first."
        ),
        details={"draft_id": str(draft_id)},
    )


async def ensure_no_other_draft(
    session: AsyncSession,
    entity_type: str,
    entity_id: uuid.UUID,
    covered: list[str] | tuple[str, ...],
    *,
    kind: str = "write",
    lang: str | None = None,
) -> None:
    """409 ``ai.draft.other_pending`` when an open draft of ``kind`` on the
    entity (in ``lang``, or any language) holds a field outside
    ``covered``: a new request limited to ``covered`` would replace it
    (one open draft per entity, language and kind) without anyone having
    reviewed it."""
    query = select(AiDraft).where(
        col(AiDraft.entity_type) == entity_type,
        col(AiDraft.entity_id) == entity_id,
        col(AiDraft.kind) == kind,
        col(AiDraft.status) == DraftStatus.PROPOSED.value,
    )
    if lang is not None:
        query = query.where(col(AiDraft.lang) == lang)
    allowed = set(covered)
    for draft in (await session.exec(query)).all():
        if set(draft.fields or {}) - allowed:
            raise other_draft_pending(draft.id)


async def supersede(session: AsyncSession, generation: AiGeneration, kind: str) -> None:
    await session.exec(
        sa_update(AiDraft)
        .where(
            col(AiDraft.entity_type) == generation.entity_type,
            col(AiDraft.entity_id) == generation.entity_id,
            col(AiDraft.lang) == generation.lang,
            col(AiDraft.kind) == kind,
            col(AiDraft.status) == DraftStatus.PROPOSED.value,
        )
        .values(status=DraftStatus.SUPERSEDED.value)
    )


def finish_generation(
    generation: AiGeneration,
    status: GenerationStatus,
    *,
    result: client.CallResult | None = None,
    error_code: str | None = None,
) -> None:
    generation.status = status.value
    generation.finished_at = datetime.now(UTC)
    generation.error_code = error_code or (result.error_code if result else None)
    drop_form_texts(generation)
    if result is None:
        generation.cost_usd = Decimal(0)
        return
    generation.model_served = result.model_served
    generation.stop_reason = result.stop_reason
    generation.request_id = (result.request_id or None) and result.request_id[:128]
    if result.cost is not None:
        tokens = result.cost.tokens
        generation.input_tokens = tokens.input
        generation.output_tokens = tokens.output
        generation.cache_write_tokens = tokens.cache_write
        generation.cache_read_tokens = tokens.cache_read
        generation.cost_usd = result.cost.usd
    elif result.error_code in {"ai.invalid_output"}:
        # No usage came back with the answer: the reservation is counted
        # as spent (the call may have been billed).
        generation.cost_usd = generation.estimated_usd
    else:
        # The API refused the request before any sampling: nothing billed.
        generation.cost_usd = Decimal(0)


async def record_result(
    session: AsyncSession,
    generation: AiGeneration,
    adapter: BaseAdapter,
    result: client.CallResult,
    sheet: FactSheet,
) -> AiDraft | None:
    """Close ``generation`` with ``result`` and, on success, add its draft
    (the previous active one becomes ``superseded``). Shared by the
    one-by-one task and the batch poller; the caller commits."""
    output: Any = result.output
    if result.status == "refused":
        finish_generation(generation, GenerationStatus.REFUSED, result=result)
        return None
    if result.status != "succeeded" or not isinstance(output, adapter.output_schema):
        finish_generation(generation, GenerationStatus.FAILED, result=result)
        return None
    # A copy model of the type (``draft_fields``, ``facts_by_field``…).
    copy: Any = output
    fields: dict[str, Any] = copy.draft_fields()
    if generation.forced and adapter.forced_fields:
        fields = {k: v for k, v in fields.items() if k in adapter.forced_fields}
    wanted = (generation.options or {}).get(FIELDS_OPTION)
    if isinstance(wanted, list) and wanted:
        fields = {k: v for k, v in fields.items() if k in wanted}
    facts_used = {k: v for k, v in copy.facts_by_field().items() if k in fields}
    # Nothing usable (the model said the facts were too thin, or wrote
    # nothing): recorded as such, nothing to review.
    insufficient = not fields
    # The texts the model was shown: a batch item recorded them when it was
    # sent (a human edit made while it ran must show as a conflict).
    sent = (generation.options or {}).get(BASE_VALUES_OPTION)
    base = sent if isinstance(sent, dict) else sheet.current
    if not insufficient:
        # Only a reviewable draft replaces the one awaiting review.
        await supersede(session, generation, "write")
    issues = check_draft(
        fields,
        facts_used,
        sheet,
        lang=generation.lang,
        specs={f.name: f for f in adapter.fields},
        service_claims=adapter.service_claims,
    )
    issues.extend(adapter.extra_checks(fields, sheet))
    draft = AiDraft(
        generation_id=generation.id,
        entity_type=generation.entity_type,
        entity_id=generation.entity_id,
        lang=generation.lang,
        kind="write",
        fields=fields,
        facts_used=facts_used,
        missing_facts=_still_missing(copy.missing_facts, sheet),
        warnings=[i.as_dict() for i in issues],
        # The facts the model was given (a batch item may be read hours
        # later: a different digest now shows « data changed »).
        facts_digest=generation.facts_digest or sheet.digest,
        base_values={k: base.get(k) for k in fields},
        field_states=dict.fromkeys(fields, FieldState.PROPOSED.value),
        status=(
            DraftStatus.INSUFFICIENT_DATA.value
            if insufficient
            else DraftStatus.PROPOSED.value
        ),
    )
    session.add(draft)
    finish_generation(
        generation,
        GenerationStatus.INSUFFICIENT_DATA
        if insufficient
        else GenerationStatus.SUCCEEDED,
        result=result,
        error_code="ai.insufficient_data" if insufficient else None,
    )
    return draft


def _still_missing(missing: list[str], sheet: FactSheet) -> list[str]:
    """The model's « missing » notes, without those the shop provided in
    its facts or instructions for this request (it just gave them)."""
    notes = [m.strip() for m in missing if m.strip()]
    given = set(provided_by_shop(sheet, notes))
    return [m for m in notes if m not in given][:20]


def _option_fields(generation: AiGeneration) -> list[str] | None:
    wanted = (generation.options or {}).get(FIELDS_OPTION)
    return [str(f) for f in wanted] if isinstance(wanted, list) and wanted else None


async def close(session: AsyncSession, generation: AiGeneration) -> AiGeneration:
    """Commit the generation and hand back fresh values."""
    session.add(generation)
    await session.commit()
    await session.refresh(generation)
    return generation


async def finish_run(
    session: AsyncSession,
    generation: AiGeneration,
    result: client.CallResult,
    *,
    extra: dict[str, Any] | None = None,
) -> AiGeneration:
    """The end of every one-by-one call, once its outcome is committed: the
    operator alerts (``ai.auth_failed``, ``ai.price_unknown``), the audit
    entry ``ai.generated`` (``extra``: the task, mode, language…) and the
    budget alerts."""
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
            "entity": f"{generation.entity_type}:{generation.entity_id}",
            **(extra or {}),
            "status": generation.status,
            "model": generation.model_served or generation.model_requested,
            "cost_usd": str(generation.cost_usd),
        },
    )
    await budget.check_alerts(session)
    # The audit and the alert markers committed: hand back fresh values.
    await session.refresh(generation)
    return generation


async def run_generation(
    session: AsyncSession, generation: AiGeneration
) -> AiGeneration:
    """Build, call, check and write. Commits; returns the generation."""
    if not await module_enabled(session, "ai_writing"):
        # Loaded again: a commit may have expired it (its options are read).
        await session.refresh(generation)
        finish_generation(
            generation, GenerationStatus.CANCELED, error_code="module.disabled"
        )
        return await close(session, generation)
    if generation.task == AiTask.TRANSLATE.value:
        from app.features.ai_writing.translate import run_translation

        return await run_translation(session, generation)
    if generation.task in IMAGE_TASKS:
        from app.features.ai_writing.image_assist import run_image

        return await run_image(session, generation)
    adapter = find_adapter(generation.entity_type)
    if (
        adapter is not None
        and adapter.advise_task
        and generation.task == adapter.advise_task
    ):
        return await adapter.run_advice(session, generation)
    known = (
        adapter is not None and bool(adapter.task) and generation.task == adapter.task
    )
    entity = (
        await adapter.load(session, generation.entity_id)
        if adapter is not None and known
        else None
    )
    if adapter is None or entity is None:
        code = (
            adapter.not_found_code
            if adapter is not None and known
            else "ai.task.unsupported"
        )
        finish_generation(generation, GenerationStatus.FAILED, error_code=code)
        return await close(session, generation)

    generation.status = GenerationStatus.RUNNING.value
    generation = await close(session, generation)
    await session.refresh(entity)

    try:
        sheet = await adapter.sheet(session, entity, human_facts=generation.human_facts)
    except LookupError:
        # A « Notre sélection » line whose brand or product went meanwhile.
        finish_generation(
            generation, GenerationStatus.FAILED, error_code=adapter.not_found_code
        )
        return await close(session, generation)
    # What the shop states in its instructions is a fact of this draft.
    add_shop_instructions(sheet, generation.instructions)
    research = await _read_website(session, generation, entity, sheet)
    style = str(await _setting("ai_style_notes", session) or "")
    result = await client.call_structured(
        system=prompts.system_blocks(style, task=adapter.system_task),
        user=adapter.user_turn(
            sheet,
            instructions=generation.instructions,
            forced=generation.forced,
            fields=_option_fields(generation),
        ),
        schema=adapter.output_schema,
        model=generation.model_requested,
        effort=generation.effort or "medium",
    )
    generation.facts_digest = sheet.digest

    draft = await record_result(session, generation, adapter, result, sheet)
    if research is not None:
        _count_research(generation, draft, research, result)
    generation = await close(session, generation)
    if research is not None:
        for unknown in research.unknown_models:
            await alert("ai.price_unknown", source="ai_writing", model=unknown)
    return await finish_run(session, generation, result)


#: Seconds the website reading may take: the draft still has its own call
#: to make within the ARQ job timeout (600 s).
WEB_RESEARCH_TIMEOUT = 150.0


async def _read_website(
    session: AsyncSession,
    generation: AiGeneration,
    entity: Any,
    sheet: FactSheet,
) -> web_research.ResearchResult | None:
    """Read the official website planned at request time; its ``W`` lines
    join ``sheet`` and are kept on the generation. ``None``: none planned."""
    from app.features.product.services.brand_update import website_domain

    url = (generation.options or {}).get(web_research.WEB_URL_OPTION)
    domain = website_domain(url) if isinstance(url, str) else None
    if not url or not domain:
        return None
    model = _web_model(generation) or str(
        await _setting("ai_web_model", session) or "claude-sonnet-5-5"
    )
    # The timeout is inside: a reading cut short still reports its cost.
    research = await web_research.research_brand(
        str(getattr(entity, "name", "") or ""),
        url,
        domain,
        model=model,
        timeout=WEB_RESEARCH_TIMEOUT,
    )
    generation.options = {
        **(generation.options or {}),
        web_research.WEB_FACTS_OPTION: research.facts,
        web_research.WEB_INFO_OPTION: research.info(),
    }
    web_research.add_web_facts(sheet, research.facts)
    return research


def _web_model(generation: AiGeneration) -> str | None:
    model = (generation.options or {}).get(web_research.WEB_MODEL_OPTION)
    return model if isinstance(model, str) and model else None


def _count_research(
    generation: AiGeneration,
    draft: AiDraft | None,
    research: web_research.ResearchResult,
    result: client.CallResult | None = None,
) -> None:
    """Add the website reading to the generation's cost and tokens, and tell
    the reviewer when it brought nothing (``_sheet`` / ``web_unavailable``).

    A draft answer without usage is counted at its reservation
    (:func:`finish_generation`), which held the reading's too: that share is
    taken back before the reading's real cost is added."""
    if (
        result is not None
        and result.cost is None
        and result.error_code == "ai.invalid_output"
        and generation.cost_usd
    ):
        model = _web_model(generation)
        if model is not None:
            generation.cost_usd = max(
                Decimal(0), generation.cost_usd - web_research.estimate(model)
            )
    if research.cost is not None:
        tokens = research.cost.tokens
        generation.input_tokens = (generation.input_tokens or 0) + tokens.input
        generation.output_tokens = (generation.output_tokens or 0) + tokens.output
        generation.cache_write_tokens = (
            generation.cache_write_tokens or 0
        ) + tokens.cache_write
        generation.cache_read_tokens = (
            generation.cache_read_tokens or 0
        ) + tokens.cache_read
    generation.cost_usd = (generation.cost_usd or Decimal(0)) + research.usd
    if draft is not None and not research.facts:
        draft.warnings = [
            *(draft.warnings or []),
            {
                "field": "_sheet",
                "code": "web_unavailable",
                "blocking": False,
                "detail": research.error_code,
            },
        ]


async def ai_generate_task(_ctx: dict[str, Any], generation_id: str) -> dict[str, Any]:
    """ARQ task: run one queued generation (idempotent: a generation already
    started or finished is left alone)."""
    from app.core.db import engine

    try:
        gen_id = uuid.UUID(generation_id)
    except ValueError:
        return {"status": "error", "message": "invalid generation id"}
    async with AsyncSession(engine) as session:
        generation = await session.get(AiGeneration, gen_id)
        if generation is None:
            return {"status": "error", "message": "generation not found"}
        if generation.status != GenerationStatus.QUEUED.value:
            return {"status": "skipped", "generation_status": generation.status}
        try:
            done = await run_generation(session, generation)
        except Exception:
            logger.exception("AI generation %s crashed", gen_id)
            await session.rollback()
            failed = await session.get(AiGeneration, gen_id)
            if failed is not None and failed.status in {
                GenerationStatus.QUEUED.value,
                GenerationStatus.RUNNING.value,
            }:
                finish_generation(
                    failed, GenerationStatus.FAILED, error_code="ai.unavailable"
                )
                # A call may have been paid before the crash.
                failed.cost_usd = failed.estimated_usd
                session.add(failed)
                await session.commit()
            raise
        # The outcome of the call is the generation's, not the task's: a
        # refusal or an API outage is shown in the admin, not alerted twice.
        return {"status": "ok", "generation_status": done.status}


__all__ = [
    "drop_form_texts",
    "ensure_no_other_draft",
    "other_draft_pending",
    "text_digest",
    "TEXTS_OPTION",
    "TEXTS_PRIVATE_OPTION",
    "finish_generation",
    "record_result",
    "supersede",
    "BASE_VALUES_OPTION",
    "AssistAsk",
    "FIELDS_OPTION",
    "close",
    "field_not_allowed",
    "wanted_fields",
    "finish_run",
    "request_ask",
    "resolve",
    "load_entity",
    "load_sheet",
    "not_found",
    "TASK_NAME",
    "ai_generate_task",
    "interactive_model",
    "request_generation",
    "reserve_and_enqueue",
    "run_generation",
    "thin_data",
]
