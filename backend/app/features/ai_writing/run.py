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

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel
from sqlalchemy import update as sa_update
from sqlmodel import col
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.errors import AppError
from app.core.i18n import default_locale
from app.core.operator_messages import alert
from app.features.ai_writing import budget, client, costs, prompts
from app.features.ai_writing.facts import (
    FactSheet,
    brand_sheet,
    highlight_sheet,
    load_product_facts,
)
from app.features.ai_writing.models import (
    AiDraft,
    AiGeneration,
    AiTask,
    DraftStatus,
    FieldState,
    GenerationStatus,
)
from app.features.ai_writing.schemas import (
    BRAND_FORCED_FIELDS,
    FORCED_FIELDS,
    TASK_ENTITY,
    BrandCopy,
    GenerationCreate,
    HighlightCopy,
    ProductCopy,
)
from app.features.ai_writing.validate import check_draft
from app.features.blog.models import BlogPost
from app.features.product.models.brand import Brand, BrandHighlight
from app.features.product.models.product import Product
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
    """Too little to write from, so nothing is sent unless forced.

    A product: no Icecat and fewer content facts (the human's included) than
    ``ai_min_facts``. A brand: nothing of it on sale and no fact typed by a
    person (the catalogue is all the model would know). A « Notre sélection »
    line always has its product's facts.
    """
    if sheet.kind == "brand":
        return not sheet.catalogue_size and not sheet.human
    if sheet.kind == "brand_highlight":
        return False
    return not sheet.has_icecat and sheet.content_count + len(sheet.human) < min_facts


@dataclass(frozen=True)
class TaskSpec:
    """What differs from one kind of draft to the next."""

    task: AiTask
    entity_type: str
    schema: type[BaseModel]
    user_turn: Callable[..., str]
    #: The fields a forced call (thin data) may propose.
    forced_fields: tuple[str, ...]


TASKS: dict[str, TaskSpec] = {
    AiTask.PRODUCT_SHEET.value: TaskSpec(
        AiTask.PRODUCT_SHEET,
        "product",
        ProductCopy,
        prompts.product_user_turn,
        FORCED_FIELDS,
    ),
    AiTask.BRAND_SHEET.value: TaskSpec(
        AiTask.BRAND_SHEET,
        "brand",
        BrandCopy,
        prompts.brand_user_turn,
        BRAND_FORCED_FIELDS,
    ),
    AiTask.BRAND_HIGHLIGHT.value: TaskSpec(
        AiTask.BRAND_HIGHLIGHT,
        "brand_highlight",
        HighlightCopy,
        prompts.highlight_user_turn,
        (),
    ),
}

_NOT_FOUND: dict[str, tuple[str, str]] = {
    "blog_post": ("blog.post.not_found", "Article not found."),
    "product": ("product.not_found", "Product not found."),
    "brand": ("brand.not_found", "Brand not found."),
    "brand_highlight": (
        "brand.highlight_not_found",
        "This line of the selection no longer exists.",
    ),
}
_MODELS: dict[str, Any] = {
    "blog_post": BlogPost,
    "product": Product,
    "brand": Brand,
    "brand_highlight": BrandHighlight,
}


async def load_entity(
    session: AsyncSession, entity_type: str, entity_id: uuid.UUID
) -> Any | None:
    """The product, brand or « Notre sélection » line a draft is about."""
    model = _MODELS.get(entity_type)
    return await session.get(model, entity_id) if model is not None else None


def not_found(entity_type: str, entity_id: uuid.UUID) -> AppError:
    code, message = _NOT_FOUND.get(entity_type, _NOT_FOUND["product"])
    return AppError(
        code=code,
        status_code=404,
        message=message,
        details={"entity_id": str(entity_id)},
    )


async def load_sheet(
    session: AsyncSession,
    entity_type: str,
    entity: Any,
    *,
    human_facts: str | None = None,
) -> FactSheet:
    """The fact sheet of an entity (the ``H`` lines typed for one request
    included)."""
    if entity_type == "brand":
        return await brand_sheet(session, entity, human_facts=human_facts)
    if entity_type == "brand_highlight":
        return await highlight_sheet(session, entity, human_facts=human_facts)
    return await load_product_facts(session, entity, human_facts=human_facts)


def _unsupported(task: str, lang: str) -> AppError:
    return AppError(
        code="ai.task.unsupported",
        status_code=400,
        message="This kind of draft is not available yet.",
        details={"task": task, "lang": lang},
    )


async def request_generation(
    session: AsyncSession, payload: GenerationCreate, actor: User
) -> AiGeneration:
    """Reserve the budget, record the generation and queue it.

    On thin data (no Icecat, fewer facts than ``ai_min_facts``) and without
    ``force``, nothing is called: the generation is recorded as
    ``insufficient_data`` at no cost.
    """
    if payload.task == AiTask.BLOG_ASSIST.value:
        from app.features.ai_writing.blog_assist import request_blog_assist

        return await request_blog_assist(session, payload, actor)
    if payload.task == AiTask.TRANSLATE.value:
        from app.features.ai_writing.translate import request_translation

        return await request_translation(
            session,
            payload.entity_type,
            payload.entity_id,
            actor,
            lang=payload.lang,
            instructions=payload.instructions,
        )
    lang = (payload.lang or default_locale()).lower()
    if lang != default_locale() or TASK_ENTITY.get(payload.task) != payload.entity_type:
        # Drafts are written in the shop's language; translations come with
        # lot 4. A task writes for one kind of entity only.
        raise _unsupported(payload.task, lang)
    spec = TASKS[payload.task]
    entity = await load_entity(session, spec.entity_type, payload.entity_id)
    if entity is None:
        raise not_found(spec.entity_type, payload.entity_id)
    sheet = await load_sheet(
        session, spec.entity_type, entity, human_facts=payload.human_facts
    )
    model, effort = await interactive_model(session)
    generation = AiGeneration(
        task=spec.task.value,
        entity_type=spec.entity_type,
        entity_id=payload.entity_id,
        lang=lang,
        mode="interactive",
        model_requested=model,
        effort=effort,
        prompt_version=prompts.VERSION_BY_TASK[spec.task.value],
        facts_digest=sheet.digest,
        instructions=(payload.instructions or "").strip() or None,
        human_facts=(payload.human_facts or "").strip() or None,
        forced=payload.force,
        requested_by_id=actor.id,
    )
    min_facts = int(await _setting("ai_min_facts", session) or 0)
    if thin_data(sheet, min_facts) and not payload.force:
        generation.status = GenerationStatus.INSUFFICIENT_DATA.value
        generation.error_code = "ai.insufficient_data"
        generation.cost_usd = Decimal(0)
        generation.finished_at = datetime.now(UTC)
        session.add(generation)
        await session.commit()
        await session.refresh(generation)
        return generation

    generation.estimated_usd = costs.estimate(model)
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
        from app.core.arq_worker import get_redis_pool

        redis = await get_redis_pool()
        await redis.enqueue_job(
            TASK_NAME,
            str(generation.id),
            _job_id=f"ai_gen_{generation.id}",
            _max_tries=1,
        )
    except Exception as exc:  # noqa: BLE001 - Redis down: release and say so
        logger.exception("AI generation %s could not be queued", generation.id)
        generation.status = GenerationStatus.FAILED.value
        generation.error_code = "ai.queue_failed"
        generation.cost_usd = Decimal(0)
        generation.finished_at = datetime.now(UTC)
        session.add(generation)
        await session.commit()
        raise AppError(
            code="ai.queue_failed",
            status_code=503,
            message="The draft could not be queued; try again in a moment.",
            details={"generation_id": str(generation.id)},
        ) from exc
    return generation


#: ``AiGeneration.options`` key of a batch item: the entity's texts when the
#: batch was sent (the draft's ``base_values``).
BASE_VALUES_OPTION = "base_values"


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
    spec: TaskSpec,
    result: client.CallResult,
    sheet: FactSheet,
) -> AiDraft | None:
    """Close ``generation`` with ``result`` and, on success, add its draft
    (the previous active one becomes ``superseded``). Shared by the
    one-by-one task and the batch poller; the caller commits."""
    output = result.output
    if result.status == "refused":
        finish_generation(generation, GenerationStatus.REFUSED, result=result)
        return None
    if result.status != "succeeded" or not isinstance(
        output, ProductCopy | BrandCopy | HighlightCopy
    ):
        finish_generation(generation, GenerationStatus.FAILED, result=result)
        return None
    fields = output.draft_fields()
    if generation.forced and spec.forced_fields:
        fields = {k: v for k, v in fields.items() if k in spec.forced_fields}
    facts_used = {k: v for k, v in output.facts_by_field().items() if k in fields}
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
    draft = AiDraft(
        generation_id=generation.id,
        entity_type=generation.entity_type,
        entity_id=generation.entity_id,
        lang=generation.lang,
        kind="write",
        fields=fields,
        facts_used=facts_used,
        missing_facts=[m.strip() for m in output.missing_facts if m.strip()][:20],
        warnings=[
            i.as_dict()
            for i in check_draft(fields, facts_used, sheet, lang=generation.lang)
        ],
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


async def run_generation(
    session: AsyncSession, generation: AiGeneration
) -> AiGeneration:
    """Build, call, check and write. Commits; returns the generation."""
    if not await module_enabled(session, "ai_writing"):
        finish_generation(
            generation, GenerationStatus.CANCELED, error_code="module.disabled"
        )
        session.add(generation)
        await session.commit()
        await session.refresh(generation)
        return generation
    if generation.task == AiTask.TRANSLATE.value:
        from app.features.ai_writing.translate import run_translation

        return await run_translation(session, generation)
    if generation.task == AiTask.BLOG_ASSIST.value:
        from app.features.ai_writing.blog_assist import run_blog_assist

        return await run_blog_assist(session, generation)
    spec = TASKS.get(generation.task)
    entity = (
        await load_entity(session, generation.entity_type, generation.entity_id)
        if spec is not None
        else None
    )
    if spec is None or entity is None:
        code = (
            _NOT_FOUND.get(generation.entity_type, _NOT_FOUND["product"])[0]
            if spec is not None
            else "ai.task.unsupported"
        )
        finish_generation(generation, GenerationStatus.FAILED, error_code=code)
        session.add(generation)
        await session.commit()
        await session.refresh(generation)
        return generation

    generation.status = GenerationStatus.RUNNING.value
    session.add(generation)
    await session.commit()
    await session.refresh(generation)
    await session.refresh(entity)

    try:
        sheet = await load_sheet(
            session, spec.entity_type, entity, human_facts=generation.human_facts
        )
    except LookupError:
        # A « Notre sélection » line whose brand or product went meanwhile.
        finish_generation(
            generation,
            GenerationStatus.FAILED,
            error_code=_NOT_FOUND[spec.entity_type][0],
        )
        session.add(generation)
        await session.commit()
        await session.refresh(generation)
        return generation
    style = str(await _setting("ai_style_notes", session) or "")
    result = await client.call_structured(
        system=prompts.system_blocks(style, task=spec.task.value),
        user=spec.user_turn(
            sheet.render(),
            human_facts=sheet.render_human(),
            instructions=generation.instructions,
            forced=generation.forced,
        ),
        schema=spec.schema,
        model=generation.model_requested,
        effort=generation.effort or "medium",
    )
    generation.facts_digest = sheet.digest

    await record_result(session, generation, spec, result, sheet)
    session.add(generation)
    await session.commit()
    await session.refresh(generation)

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
            "status": generation.status,
            "model": generation.model_served or generation.model_requested,
            "cost_usd": str(generation.cost_usd),
        },
    )
    await budget.check_alerts(session)
    # The audit and the alert markers committed: hand back fresh values.
    await session.refresh(generation)
    return generation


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
    "TASKS",
    "finish_generation",
    "record_result",
    "supersede",
    "BASE_VALUES_OPTION",
    "TaskSpec",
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
