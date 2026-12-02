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
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import update as sa_update
from sqlmodel import col
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.errors import AppError
from app.core.i18n import default_locale
from app.core.operator_messages import alert
from app.features.ai_writing import budget, client, costs, prompts
from app.features.ai_writing.facts import FactSheet, load_product_facts
from app.features.ai_writing.models import (
    AiDraft,
    AiGeneration,
    AiTask,
    DraftStatus,
    FieldState,
    GenerationStatus,
)
from app.features.ai_writing.schemas import (
    FORCED_FIELDS,
    GenerationCreate,
    ProductCopy,
)
from app.features.ai_writing.validate import check_draft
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
    """No Icecat and fewer content facts (the human's included) than
    ``ai_min_facts``."""
    return not sheet.has_icecat and sheet.content_count + len(sheet.human) < min_facts


async def _product(session: AsyncSession, product_id: uuid.UUID) -> Product:
    product = await session.get(Product, product_id)
    if product is None:
        raise AppError(
            code="product.not_found",
            status_code=404,
            message="Product not found.",
            details={"product_id": str(product_id)},
        )
    return product


async def request_generation(
    session: AsyncSession, payload: GenerationCreate, actor: User
) -> AiGeneration:
    """Reserve the budget, record the generation and queue it.

    On thin data (no Icecat, fewer facts than ``ai_min_facts``) and without
    ``force``, nothing is called: the generation is recorded as
    ``insufficient_data`` at no cost.
    """
    lang = (payload.lang or default_locale()).lower()
    if lang != default_locale():
        # Lot 1 writes in the shop's language; translations come with lot 4.
        raise AppError(
            code="ai.task.unsupported",
            status_code=400,
            message="This kind of draft is not available yet.",
            details={"task": payload.task, "lang": lang},
        )
    product = await _product(session, payload.entity_id)
    sheet = await load_product_facts(session, product, human_facts=payload.human_facts)
    model, effort = await interactive_model(session)
    generation = AiGeneration(
        task=AiTask.PRODUCT_SHEET.value,
        entity_type="product",
        entity_id=product.id,
        lang=lang,
        mode="interactive",
        model_requested=model,
        effort=effort,
        prompt_version=prompts.PROMPT_VERSION,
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


async def _supersede(
    session: AsyncSession, generation: AiGeneration, kind: str
) -> None:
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


def _finish(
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
        # The SDK lost the usage: the reservation is counted as spent.
        generation.cost_usd = generation.estimated_usd
    else:
        # The API refused the request before any sampling: nothing billed.
        generation.cost_usd = Decimal(0)


async def run_generation(
    session: AsyncSession, generation: AiGeneration
) -> AiGeneration:
    """Build, call, check and write. Commits; returns the generation."""
    if not await module_enabled(session, "ai_writing"):
        _finish(generation, GenerationStatus.CANCELED, error_code="module.disabled")
        session.add(generation)
        await session.commit()
        await session.refresh(generation)
        return generation
    product = await session.get(Product, generation.entity_id)
    if product is None:
        _finish(generation, GenerationStatus.FAILED, error_code="product.not_found")
        session.add(generation)
        await session.commit()
        await session.refresh(generation)
        return generation

    generation.status = GenerationStatus.RUNNING.value
    session.add(generation)
    await session.commit()
    await session.refresh(generation)
    await session.refresh(product)

    sheet = await load_product_facts(
        session, product, human_facts=generation.human_facts
    )
    style = str(await _setting("ai_style_notes", session) or "")
    result = await client.call_structured(
        system=prompts.system_blocks(style),
        user=prompts.product_user_turn(
            sheet.render(),
            human_facts=sheet.render_human(),
            instructions=generation.instructions,
            forced=generation.forced,
        ),
        schema=ProductCopy,
        model=generation.model_requested,
        effort=generation.effort or "medium",
    )
    generation.facts_digest = sheet.digest

    if result.status == "refused":
        _finish(generation, GenerationStatus.REFUSED, result=result)
    elif result.status != "succeeded" or not isinstance(result.output, ProductCopy):
        _finish(generation, GenerationStatus.FAILED, result=result)
    else:
        copy = result.output
        fields = copy.draft_fields()
        if generation.forced:
            fields = {k: v for k, v in fields.items() if k in FORCED_FIELDS}
        facts_used = {k: v for k, v in copy.facts_by_field().items() if k in fields}
        insufficient = copy.insufficient_data and not fields
        await _supersede(session, generation, "write")
        draft = AiDraft(
            generation_id=generation.id,
            entity_type=generation.entity_type,
            entity_id=generation.entity_id,
            lang=generation.lang,
            kind="write",
            fields=fields,
            facts_used=facts_used,
            missing_facts=[m.strip() for m in copy.missing_facts if m.strip()][:20],
            warnings=[
                i.as_dict()
                for i in check_draft(fields, facts_used, sheet, lang=generation.lang)
            ],
            facts_digest=sheet.digest,
            base_values={k: sheet.current.get(k) for k in fields},
            field_states=dict.fromkeys(fields, FieldState.PROPOSED.value),
            status=(
                DraftStatus.INSUFFICIENT_DATA.value
                if insufficient
                else DraftStatus.PROPOSED.value
            ),
        )
        session.add(draft)
        _finish(
            generation,
            GenerationStatus.INSUFFICIENT_DATA
            if insufficient
            else GenerationStatus.SUCCEEDED,
            result=result,
            error_code="ai.insufficient_data" if insufficient else None,
        )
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
                _finish(failed, GenerationStatus.FAILED, error_code="ai.unavailable")
                # A call may have been paid before the crash.
                failed.cost_usd = failed.estimated_usd
                session.add(failed)
                await session.commit()
            raise
        # The outcome of the call is the generation's, not the task's: a
        # refusal or an API outage is shown in the admin, not alerted twice.
        return {"status": "ok", "generation_status": done.status}


__all__ = [
    "TASK_NAME",
    "ai_generate_task",
    "interactive_model",
    "request_generation",
    "run_generation",
    "thin_data",
]
