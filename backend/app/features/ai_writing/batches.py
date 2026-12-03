"""Catalogue batches (lot 3): many product sheets at half price.

1. :func:`plan_batch` reads the selection and leaves out the products that
   would waste a call: too little data, a draft already waiting with the
   same facts, every target field locked by a person, or a draft already
   being written. It is the estimate (``dry_run``) and the plan.
2. :func:`create_batch` (the API) reserves the estimate under the budget
   lock, records the batch (``building``) and queues
   :func:`ai_batch_submit_task`, which plans again, records one generation
   per item (its id is the ``custom_id``), moves the reservation onto them
   and calls ``messages.batches.create`` — same frozen, cached system prompt
   as one by one, the schema in ``output_config.format``, **no fallbacks**.
3. :func:`ai_poll_batches` (cron, every 10 minutes, **not** gated on the
   module: a paid batch is always collected) retrieves the open batches;
   once one has ended it streams the results keyed by ``custom_id`` (any
   order), validates each answer, writes the drafts and the cost (half
   price, from ``usage``). It is idempotent: an item already closed is
   skipped, so a crash or a second run never writes a draft twice. Items
   without a result (expired, canceled, errored) release their reservation
   and can be resubmitted. Alerts: ``ai.batch_failed`` beyond 20 % of
   failures, ``ai.batch_stuck`` for a batch still running after 26 hours.
   It also closes the one-by-one generations a dead worker left queued or
   running (:data:`ORPHAN_AFTER`), which would otherwise hold their
   reservation and keep their entity out of the batches.

Batches are launched by hand only (no automatic batch).
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import anthropic
from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import runtime_settings
from app.core.errors import AppError
from app.core.i18n import default_locale
from app.core.operator_messages import alert
from app.features.ai_writing import budget, client, costs, prompts
from app.features.ai_writing.facts import load_product_facts
from app.features.ai_writing.models import (
    OPEN_GENERATION_STATUSES,
    AiBatch,
    AiDraft,
    AiGeneration,
    AiTask,
    BatchStatus,
    DraftStatus,
    GenerationStatus,
)
from app.features.ai_writing.registry import BaseAdapter, get_adapter
from app.features.ai_writing.run import (
    BASE_VALUES_OPTION,
    finish_generation,
    load_entity,
    not_found,
    record_result,
)
from app.features.ai_writing.schemas import PRODUCT_DRAFT_FIELDS, TranslationCopy
from app.features.ai_writing.selection import BatchSelection, selection_conditions
from app.features.product.models.product import Product
from app.features.system import audit
from app.features.system.modules import module_enabled
from app.features.user.models.user import User

logger = logging.getLogger(__name__)

SUBMIT_TASK_NAME = "ai_batch_submit_task"
#: Beyond this share of failed items, the operator is alerted.
FAILED_ALERT_SHARE = Decimal("0.2")
#: A batch still running after this long is reported (Anthropic ends a batch
#: within 24 hours; the results are kept 29 days).
STUCK_AFTER = timedelta(hours=26)
#: A batch never sent this long after it was asked (the worker was down) is
#: closed and its reservation released.
BUILDING_TIMEOUT = timedelta(hours=1)
#: The upload timed out or was cut: the batch may exist (and be billed) at
#: Anthropic. Its estimate is counted as spent and the operator alerted.
SUBMIT_UNCERTAIN = "ai.batch.submit_uncertain"
#: A one-by-one generation still queued or running this long after it was
#: asked lost its worker (deploy, OOM, a job dropped by Redis): it is closed
#: so that it no longer holds its reservation nor blocks its entity from the
#: batches (the ARQ job times out after 10 minutes).
ORPHAN_AFTER = timedelta(minutes=30)

#: Why a product was left out of a batch.
SKIP_REASONS: tuple[str, ...] = (
    "insufficient_data",
    "pending_draft",
    "locked",
    "in_progress",
)

#: Why a text was left out of a translation batch.
TRANSLATION_SKIP_REASONS: tuple[str, ...] = (
    "nothing_to_translate",
    "pending_draft",
    "in_progress",
)

#: Item statuses a resubmission takes again (a refusal stays refused: it is
#: retried one by one, with the server-side fallback).
RESUBMITTABLE: tuple[str, ...] = (
    GenerationStatus.FAILED.value,
    GenerationStatus.EXPIRED.value,
    GenerationStatus.CANCELED.value,
)


async def batch_model(session: AsyncSession) -> tuple[str, str]:
    """``(model, effort)`` of a batch (settings)."""
    model = str(
        await runtime_settings.get("ai_batch_model", session) or "claude-opus-5-5"
    )
    effort = str(await runtime_settings.get("ai_batch_effort", session) or "low")
    return model, effort


async def max_items(session: AsyncSession) -> int:
    return int(await runtime_settings.get("ai_batch_max_items", session) or 300)


@dataclass
class BatchPlan:
    """The products a batch would write for (or the texts it would
    translate), and what it would cost."""

    model: str
    effort: str
    max_items: int
    #: ``(product, fact sheet)``; for a translation batch
    #: ``(entity, TranslationSource)``.
    items: list[tuple[Any, Any]] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    task: str = AiTask.PRODUCT_SHEET.value

    @property
    def translating(self) -> bool:
        return self.task == AiTask.TRANSLATE.value

    @property
    def item_estimate(self) -> Decimal:
        if self.translating:
            return costs.translation_estimate(self.model, batch=True)
        return costs.estimate(self.model, batch=True)

    @property
    def estimated_usd(self) -> Decimal:
        return self.item_estimate * len(self.items)

    @property
    def translation_usd(self) -> Decimal:
        """The English translations the accepted texts will call for (none
        after a translation batch)."""
        if self.translating:
            return Decimal(0)
        return costs.translation_estimate(self.model) * len(self.items)


def too_large(limit: int, count: int) -> AppError:
    return AppError(
        code="ai.batch.too_large",
        status_code=400,
        message="A batch holds at most {max} products; narrow the selection.",
        details={"max": limit, "count": count},
    )


async def plan_batch(
    session: AsyncSession, selection: BatchSelection, *, task: str = "product_sheet"
) -> BatchPlan:
    """Read the selection, build each fact sheet, leave out what is not worth
    a call. Raises 400 ``ai.batch.too_large`` beyond ``ai_batch_max_items``."""
    if task == AiTask.TRANSLATE.value:
        return await plan_translation_batch(session, selection)
    if task != AiTask.PRODUCT_SHEET.value:
        raise AppError(
            code="ai.task.unsupported",
            status_code=400,
            message="This kind of draft is not available yet.",
            details={"task": task, "lang": "batch"},
        )
    model, effort = await batch_model(session)
    limit = await max_items(session)
    conditions = selection_conditions(selection)
    count = (
        await session.exec(select(func.count()).select_from(Product).where(*conditions))
    ).one()
    if int(count) > limit:
        raise too_large(limit, int(count))
    products = (
        await session.exec(
            select(Product).where(*conditions).order_by(col(Product.created_at))
        )
    ).all()
    plan = BatchPlan(model=model, effort=effort, max_items=limit)
    skipped: Counter[str] = Counter()
    if not products:
        return plan
    ids = [p.id for p in products]
    in_progress = set(
        (
            await session.exec(
                select(col(AiGeneration.entity_id)).where(
                    col(AiGeneration.entity_type) == "product",
                    col(AiGeneration.entity_id).in_(ids),
                    col(AiGeneration.status).in_(OPEN_GENERATION_STATUSES),
                )
            )
        ).all()
    )
    pending: dict[uuid.UUID, str | None] = dict(
        (
            await session.exec(
                select(col(AiDraft.entity_id), col(AiDraft.facts_digest)).where(
                    col(AiDraft.entity_type) == "product",
                    col(AiDraft.entity_id).in_(ids),
                    col(AiDraft.status) == DraftStatus.PROPOSED.value,
                    col(AiDraft.kind) == "write",
                )
            )
        ).all()
    )
    min_facts = int(await runtime_settings.get("ai_min_facts", session) or 0)
    targets = set(PRODUCT_DRAFT_FIELDS)
    for product in products:
        if product.id in in_progress:
            skipped["in_progress"] += 1
            continue
        if not selection.include_locked and targets <= set(
            product.overridden_fields or []
        ):
            skipped["locked"] += 1
            continue
        sheet = await load_product_facts(session, product)
        if get_adapter("product").thin_data(sheet, min_facts):
            skipped["insufficient_data"] += 1
            continue
        if product.id in pending and pending[product.id] == sheet.digest:
            skipped["pending_draft"] += 1
            continue
        plan.items.append((product, sheet))
    plan.skipped = {reason: skipped[reason] for reason in SKIP_REASONS}
    return plan


async def plan_translation_batch(
    session: AsyncSession, selection: BatchSelection
) -> BatchPlan:
    """A translation batch (lot 4): the texts picked (``entity_ids``), or
    every text of ``entity_type`` whose translation is missing or stale.
    Left out: nothing in the shop's language, a translation being written,
    a translation draft already waiting for the same French."""
    from app.features.ai_writing import translate

    model, _effort = await batch_model(session)
    limit = await max_items(session)
    lang = translate.target_lang()
    entity_type = selection.entity_type or "product"
    ids = list(dict.fromkeys(selection.entity_ids))
    if not ids:
        ids = [
            t.entity_id
            for t in await translate.translation_todos(session, lang, entity_type)
        ]
    if len(ids) > limit:
        raise too_large(limit, len(ids))
    plan = BatchPlan(
        model=model,
        effort=translate.TRANSLATE_EFFORT,
        max_items=limit,
        task=AiTask.TRANSLATE.value,
    )
    skipped: Counter[str] = Counter()
    if ids:
        in_progress = set(
            (
                await session.exec(
                    select(col(AiGeneration.entity_id)).where(
                        col(AiGeneration.entity_type) == entity_type,
                        col(AiGeneration.entity_id).in_(ids),
                        col(AiGeneration.task) == AiTask.TRANSLATE.value,
                        col(AiGeneration.status).in_(OPEN_GENERATION_STATUSES),
                    )
                )
            ).all()
        )
        pending: dict[uuid.UUID, str | None] = dict(
            (
                await session.exec(
                    select(col(AiDraft.entity_id), col(AiDraft.facts_digest)).where(
                        col(AiDraft.entity_type) == entity_type,
                        col(AiDraft.entity_id).in_(ids),
                        col(AiDraft.status) == DraftStatus.PROPOSED.value,
                        col(AiDraft.kind) == "translate",
                        col(AiDraft.lang) == lang,
                    )
                )
            ).all()
        )
        for entity_id in ids:
            if entity_id in in_progress:
                skipped["in_progress"] += 1
                continue
            entity = await load_entity(session, entity_type, entity_id)
            if entity is None:
                skipped["nothing_to_translate"] += 1
                continue
            try:
                get_adapter(entity_type).check_translate(entity)
            except AppError:
                # A legal page: never translated by the AI.
                skipped["nothing_to_translate"] += 1
                continue
            try:
                source = await translate.load_source(session, entity_type, entity, lang)
            except LookupError:
                skipped["nothing_to_translate"] += 1
                continue
            if not source.texts:
                skipped["nothing_to_translate"] += 1
                continue
            if pending.get(entity_id) == source.digest:
                skipped["pending_draft"] += 1
                continue
            plan.items.append((entity, source))
    plan.skipped = {reason: skipped[reason] for reason in TRANSLATION_SKIP_REASONS}
    return plan


def _queue_failed(batch_id: uuid.UUID) -> AppError:
    return AppError(
        code="ai.queue_failed",
        status_code=503,
        message="The draft could not be queued; try again in a moment.",
        details={"batch_id": str(batch_id)},
    )


async def create_batch(
    session: AsyncSession,
    selection: BatchSelection,
    actor: User,
    *,
    task: str = "product_sheet",
) -> tuple[BatchPlan, AiBatch]:
    """Reserve the estimate, record the batch and queue its submission."""
    plan = await plan_batch(session, selection, task=task)
    if not plan.items:
        raise AppError(
            code="ai.batch.empty",
            status_code=400,
            message="Nothing to send: every selected product was left out.",
            details={"skipped": plan.skipped},
        )
    estimate = plan.estimated_usd
    await budget.reserve(session, estimate)
    batch = AiBatch(
        task=task,
        selection=selection.model_dump(mode="json"),
        status=BatchStatus.BUILDING.value,
        model=plan.model,
        effort=plan.effort,
        items_total=len(plan.items),
        skipped=plan.skipped,
        reserved_usd=estimate,
        requested_by_id=actor.id,
    )
    session.add(batch)
    await session.commit()  # releases the budget lock, reservation visible
    await session.refresh(batch)
    try:
        from app.core.arq_worker import get_redis_pool

        redis = await get_redis_pool()
        await redis.enqueue_job(
            SUBMIT_TASK_NAME,
            str(batch.id),
            _job_id=f"ai_batch_{batch.id}",
            _max_tries=1,
        )
    except Exception as exc:  # noqa: BLE001 - Redis down: release and say so
        logger.exception("AI batch %s could not be queued", batch.id)
        batch.status = BatchStatus.FAILED.value
        batch.error_code = "ai.queue_failed"
        batch.ended_at = datetime.now(UTC)
        session.add(batch)
        await session.commit()
        raise _queue_failed(batch.id) from exc
    await audit.record(
        session=session,
        event="ai.batch.requested",
        actor_id=actor.id,
        details={
            "batch": str(batch.id),
            "items": len(plan.items),
            "estimated_usd": str(estimate),
        },
    )
    await session.refresh(batch)
    return plan, batch


async def _close(
    session: AsyncSession, batch: AiBatch, status: BatchStatus, error_code: str
) -> None:
    batch.status = status.value
    batch.error_code = error_code
    batch.ended_at = datetime.now(UTC)
    session.add(batch)
    await session.commit()
    await session.refresh(batch)


async def submit_batch(session: AsyncSession, batch: AiBatch) -> AiBatch:
    """Plan again, record the items, move the reservation, send the batch."""
    if not await module_enabled(session, "ai_writing"):
        await _close(session, batch, BatchStatus.CANCELED, "module.disabled")
        return batch
    if not client.api_key_present():
        await _close(session, batch, BatchStatus.FAILED, "ai.not_configured")
        return batch
    try:
        plan = await plan_batch(
            session, BatchSelection.model_validate(batch.selection), task=batch.task
        )
    except AppError as exc:
        await session.rollback()
        await _close(session, batch, BatchStatus.FAILED, exc.code)
        return batch
    if not plan.items:
        batch.skipped = plan.skipped
        await _close(session, batch, BatchStatus.FAILED, "ai.batch.empty")
        return batch

    style = str(await runtime_settings.get("ai_style_notes", session) or "")
    system = prompts.system_blocks(style, task=batch.task)
    per_item = plan.item_estimate
    total = per_item * len(plan.items)
    held = batch.reserved_usd
    try:
        await budget.reserve(session, total, replacing=held)
    except AppError as exc:
        # ``reserve`` rolled back: the batch row is read again.
        await session.refresh(batch)
        await _close(session, batch, BatchStatus.FAILED, exc.code)
        return batch

    generations: list[AiGeneration] = []
    requests: list[dict[str, Any]] = []
    for entity, sheet in plan.items:
        generation = AiGeneration(
            task=batch.task,
            entity_type=sheet.entity_type if plan.translating else "product",
            entity_id=entity.id,
            lang=sheet.lang if plan.translating else default_locale(),
            mode="batch",
            batch_id=batch.id,
            model_requested=plan.model,
            effort=plan.effort,
            prompt_version=prompts.VERSION_BY_TASK[batch.task],
            facts_digest=sheet.digest,
            # The texts the model is shown: accepting conflicts with a human
            # edit made while the batch ran.
            options=None
            if plan.translating
            else {BASE_VALUES_OPTION: dict(sheet.current)},
            estimated_usd=per_item,
            requested_by_id=batch.requested_by_id,
        )
        generations.append(generation)
        requests.append(
            client.batch_request(
                custom_id=str(generation.id),
                system=system,
                user=_batch_user_turn(batch.task, sheet),
                schema=_batch_schema(batch.task),
                model=plan.model,
                effort=plan.effort,
            )
        )
    session.add_all(generations)
    # The items hold the reservation from now on: the batch gives its own
    # up in the same transaction (nothing is counted twice).
    batch.reserved_usd = Decimal(0)
    batch.items_total = len(generations)
    batch.skipped = plan.skipped
    session.add(batch)
    await session.commit()  # releases the budget lock

    error_code: str | None = None
    remote: Any = None
    try:
        # Never retried: a POST that timed out may have been accepted, and a
        # retry would create (and bill) a second batch.
        api = client.get_client().with_options(max_retries=0)
        remote = await api.messages.batches.create(requests=requests)
    except client.AiNotConfigured:
        error_code = "ai.not_configured"
    except anthropic.APIConnectionError:
        # Timed out or cut after the upload: Anthropic may have the batch.
        error_code = SUBMIT_UNCERTAIN
    except client.BATCH_ERRORS as exc:
        error_code = client.batch_error_code(exc)

    await session.refresh(batch)
    batch.reserved_usd = total
    if batch.status != BatchStatus.BUILDING.value and error_code is None:
        # Canceled while being sent: Anthropic is asked to stop, and the
        # poller collects what was done (and paid) all the same.
        try:
            await client.get_client().messages.batches.cancel(remote.id)
        except (client.AiNotConfigured, anthropic.AnthropicError):
            logger.warning("AI batch %s: cancel after submission failed", batch.id)
        batch.cancel_requested_at = batch.cancel_requested_at or datetime.now(UTC)
        batch.error_code = None
        batch.ended_at = None
    if error_code is not None:
        uncertain = error_code == SUBMIT_UNCERTAIN
        for generation in generations:
            await session.refresh(generation)
            finish_generation(
                generation, GenerationStatus.FAILED, error_code=error_code
            )
            if uncertain:
                # It may run and be billed: counted as spent, not released.
                generation.cost_usd = generation.estimated_usd
            session.add(generation)
        batch.failed_count = len(generations)
        batch.cost_usd = total if uncertain else Decimal(0)
        await _close(session, batch, BatchStatus.FAILED, error_code)
        if error_code == "ai.auth_failed":
            await alert("ai.auth_failed", source="ai_writing")
        if uncertain:
            await alert(
                "ai.batch_submit_uncertain",
                source="ai_writing",
                batch=short_id(batch),
                items=len(generations),
                amount=f"{total:.2f}",
                sent=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
            )
        return batch

    batch.anthropic_batch_id = str(getattr(remote, "id", "") or "")[:128] or None
    batch.status = BatchStatus.SUBMITTED.value
    batch.submitted_at = datetime.now(UTC)
    session.add(batch)
    await session.commit()
    await session.refresh(batch)
    await audit.record(
        session=session,
        event="ai.batch.submitted",
        actor_id=batch.requested_by_id,
        details={
            "batch": str(batch.id),
            "anthropic_batch_id": batch.anthropic_batch_id,
            "items": batch.items_total,
            "reserved_usd": str(total),
        },
    )
    await session.refresh(batch)
    return batch


def _batch_user_turn(task: str, sheet: Any) -> str:
    if task == AiTask.TRANSLATE.value:
        from app.features.ai_writing import translate

        return translate.user_turn(sheet)
    user = _task_adapter(task).user_turn(sheet)
    assert isinstance(user, str)  # a batch sends no image
    return user


def _task_adapter(task: str) -> BaseAdapter:
    """The content type a batch writes for (product sheets only, lot 3)."""
    adapter = get_adapter("product")
    if task != adapter.task:
        raise ValueError(f"no batch for {task}")
    return adapter


def _batch_schema(task: str) -> type[BaseModel]:
    if task == AiTask.TRANSLATE.value:
        return TranslationCopy
    return _task_adapter(task).output_schema


async def ai_batch_submit_task(_ctx: dict[str, Any], batch_id: str) -> dict[str, Any]:
    """ARQ task (journaled): build and send one batch. A batch no longer
    ``building`` (canceled meanwhile, already sent) is left alone."""
    from app.core.db import engine

    try:
        key = uuid.UUID(batch_id)
    except ValueError:
        return {"status": "error", "message": "invalid batch id"}
    async with AsyncSession(engine) as session:
        batch = await session.get(AiBatch, key)
        if batch is None:
            return {"status": "error", "message": "batch not found"}
        if batch.status != BatchStatus.BUILDING.value:
            return {"status": "skipped", "batch_status": batch.status}
        try:
            done = await submit_batch(session, batch)
        except Exception:
            logger.exception("AI batch %s crashed while being sent", key)
            await session.rollback()
            await _fail_building(session, key, "ai.unavailable")
            raise
        if done.status == BatchStatus.FAILED.value:
            # Shown in the admin; the journal records why, without alerting
            # twice for an outage the admin already sees.
            return {
                "status": "ok",
                "batch_status": done.status,
                "error": done.error_code,
            }
        return {"status": "ok", "batch_status": done.status, "items": done.items_total}


async def _fail_building(
    session: AsyncSession, batch_id: uuid.UUID, error_code: str
) -> None:
    """Close a batch never sent and release what its items reserved."""
    batch = await session.get(AiBatch, batch_id)
    if batch is None or batch.status != BatchStatus.BUILDING.value:
        return
    open_items = (
        await session.exec(
            select(AiGeneration).where(
                col(AiGeneration.batch_id) == batch_id,
                col(AiGeneration.status).in_(OPEN_GENERATION_STATUSES),
            )
        )
    ).all()
    for generation in open_items:
        finish_generation(generation, GenerationStatus.FAILED, error_code=error_code)
        session.add(generation)
    batch.failed_count = len(open_items)
    await _close(session, batch, BatchStatus.FAILED, error_code)


# --------------------------------------------------------------------------
# Collecting


async def _process_item(
    session: AsyncSession, generation: AiGeneration, outcome: Any
) -> client.CallResult | None:
    """Close one item from its result line; returns the call result of a
    ``succeeded`` line (for its cost alerts)."""
    kind = getattr(outcome, "type", None)
    if kind == "succeeded" and generation.task == AiTask.TRANSLATE.value:
        return await _process_translation(session, generation, outcome)
    if kind == "succeeded":
        adapter = _task_adapter(generation.task)
        result = client.batch_message_result(
            getattr(outcome, "message", None), adapter.output_schema
        )
        entity = await load_entity(
            session, generation.entity_type, generation.entity_id
        )
        if entity is None:
            # Paid, but the product went meanwhile: nothing to review.
            finish_generation(
                generation,
                GenerationStatus.FAILED,
                result=result,
                error_code="product.not_found",
            )
            return result
        sheet = await load_product_facts(session, entity)
        await record_result(session, generation, adapter, result, sheet)
        return result
    if kind == "expired":
        finish_generation(
            generation, GenerationStatus.EXPIRED, error_code="ai.batch_expired"
        )
    elif kind == "canceled":
        finish_generation(
            generation, GenerationStatus.CANCELED, error_code="ai.batch_canceled"
        )
    else:
        # ``errored``: an invalid request or a server error, not billed.
        finish_generation(
            generation, GenerationStatus.FAILED, error_code="ai.batch_item_failed"
        )
    return None


async def _process_translation(
    session: AsyncSession, generation: AiGeneration, outcome: Any
) -> client.CallResult:
    """A translated item: checked against the French of now (it may have
    changed since the batch was sent: the draft then reads « changed » and
    cannot be accepted)."""
    from app.features.ai_writing import translate

    result = client.batch_message_result(
        getattr(outcome, "message", None), TranslationCopy
    )
    entity = await load_entity(session, generation.entity_type, generation.entity_id)
    source = None
    if entity is not None:
        try:
            source = await translate.load_source(
                session, generation.entity_type, entity, generation.lang
            )
        except LookupError:
            source = None
    if source is None:
        finish_generation(
            generation,
            GenerationStatus.FAILED,
            result=result,
            error_code=not_found(generation.entity_type, generation.entity_id).code,
        )
        return result
    await translate.record_translation(session, generation, result, source)
    return result


async def _items(session: AsyncSession, batch_id: uuid.UUID) -> list[AiGeneration]:
    return list(
        (
            await session.exec(
                select(AiGeneration).where(col(AiGeneration.batch_id) == batch_id)
            )
        ).all()
    )


async def recount(session: AsyncSession, batch: AiBatch) -> None:
    """The batch's counters and cost, from its items."""
    items = await _items(session, batch.id)
    by_status = Counter(g.status for g in items)
    batch.items_total = len(items)
    batch.succeeded_count = by_status[GenerationStatus.SUCCEEDED.value]
    batch.insufficient_count = by_status[GenerationStatus.INSUFFICIENT_DATA.value]
    batch.refused_count = by_status[GenerationStatus.REFUSED.value]
    batch.failed_count = by_status[GenerationStatus.FAILED.value]
    batch.expired_count = by_status[GenerationStatus.EXPIRED.value]
    batch.canceled_count = by_status[GenerationStatus.CANCELED.value]
    batch.cost_usd = sum(
        (g.cost_usd for g in items if g.cost_usd is not None), Decimal(0)
    )


def failure_count(batch: AiBatch) -> int:
    """Failed items, for the alert (a cancellation asked for is not one)."""
    failed = batch.failed_count + batch.expired_count
    if batch.cancel_requested_at is None:
        failed += batch.canceled_count
    return failed


async def collect_results(session: AsyncSession, api: Any, batch: AiBatch) -> AiBatch:
    """Read an ended batch's results and close it (idempotent)."""
    batch_id = batch.id
    items = {str(g.id): g for g in await _items(session, batch_id)}
    unknown_models: set[str] = set()
    auth_failed = False
    stream = await api.messages.batches.results(batch.anthropic_batch_id)
    async for line in stream:
        generation = items.get(str(getattr(line, "custom_id", "")))
        if generation is None:
            continue  # not ours
        await session.refresh(generation)
        if generation.status not in OPEN_GENERATION_STATUSES:
            continue  # already written by an earlier run
        result = await _process_item(session, generation, getattr(line, "result", None))
        session.add(generation)
        # One item at a time: a crash half-way leaves the done ones done.
        await session.commit()
        if result is not None and result.cost is not None:
            unknown_models.update(result.cost.unknown_models)
        auth_failed = auth_failed or (
            result is not None and result.error_code == "ai.auth_failed"
        )

    # Items with no result line (should not happen) release their share.
    for generation in await _items(session, batch_id):
        if generation.status in OPEN_GENERATION_STATUSES:
            finish_generation(
                generation, GenerationStatus.EXPIRED, error_code="ai.batch_expired"
            )
            session.add(generation)
    await session.commit()

    await session.refresh(batch)
    await recount(session, batch)
    batch.status = (
        BatchStatus.CANCELED.value
        if batch.cancel_requested_at is not None
        else BatchStatus.ENDED.value
    )
    batch.ended_at = datetime.now(UTC)
    session.add(batch)
    await session.commit()
    await session.refresh(batch)

    for model in sorted(unknown_models):
        await alert("ai.price_unknown", source="ai_writing", model=model)
    if auth_failed:
        await alert("ai.auth_failed", source="ai_writing")
    failed = failure_count(batch)
    if batch.items_total and Decimal(failed) > FAILED_ALERT_SHARE * batch.items_total:
        await alert(
            "ai.batch_failed",
            source="ai_writing",
            batch=short_id(batch),
            failed=failed,
            total=batch.items_total,
            pct=round(100 * failed / batch.items_total),
        )
    await audit.record(
        session=session,
        event="ai.batch.ended",
        actor_id=None,
        details={
            "batch": str(batch.id),
            "status": batch.status,
            "succeeded": batch.succeeded_count,
            "failed": failed,
            "cost_usd": str(batch.cost_usd),
        },
    )
    await budget.check_alerts(session)
    await session.refresh(batch)
    return batch


def short_id(batch: AiBatch) -> str:
    return str(batch.id)[:8]


async def _expire_all(session: AsyncSession, batch: AiBatch, error_code: str) -> None:
    """The batch is gone at Anthropic: close it, release its items."""
    for generation in await _items(session, batch.id):
        if generation.status in OPEN_GENERATION_STATUSES:
            finish_generation(
                generation, GenerationStatus.EXPIRED, error_code=error_code
            )
            session.add(generation)
    await session.commit()
    await session.refresh(batch)
    await recount(session, batch)
    await _close(session, batch, BatchStatus.FAILED, error_code)


async def poll_batch(session: AsyncSession, api: Any, batch: AiBatch) -> AiBatch:
    """Look at one submitted batch; collect it once it has ended."""
    await session.refresh(batch)
    if not batch.anthropic_batch_id:
        await _expire_all(session, batch, "ai.batch.not_found")
        return batch
    try:
        remote = await api.messages.batches.retrieve(batch.anthropic_batch_id)
    except client.BATCH_ERRORS as exc:
        code = client.batch_error_code(exc)
        if code == "ai.batch.not_found":
            await _expire_all(session, batch, code)
        return batch  # an outage: next tick
    if getattr(remote, "processing_status", None) != "ended":
        return batch
    try:
        return await collect_results(session, api, batch)
    except anthropic.AnthropicError:
        # Results not reachable right now: the items done are kept, the
        # others are read at the next tick.
        logger.warning("AI batch %s: results not readable yet", batch.id)
        await session.rollback()
        return batch


async def _alert_stuck(session: AsyncSession, now: datetime) -> int:
    stuck = (
        await session.exec(
            select(AiBatch).where(
                col(AiBatch.status) == BatchStatus.SUBMITTED.value,
                col(AiBatch.submitted_at) < now - STUCK_AFTER,
                col(AiBatch.stuck_alerted_at).is_(None),
            )
        )
    ).all()
    for batch in stuck:
        submitted = batch.submitted_at or now
        await alert(
            "ai.batch_stuck",
            source="ai_writing",
            batch=short_id(batch),
            hours=int((now - submitted).total_seconds() // 3600),
            submitted=submitted.strftime("%Y-%m-%d %H:%M UTC"),
        )
        batch.stuck_alerted_at = now
        session.add(batch)
    await session.commit()
    return len(stuck)


async def _close_orphans(session: AsyncSession, now: datetime) -> int:
    """Close the one-by-one generations left open by a dead worker."""
    orphans = (
        await session.exec(
            select(AiGeneration).where(
                col(AiGeneration.batch_id).is_(None),
                col(AiGeneration.status).in_(OPEN_GENERATION_STATUSES),
                col(AiGeneration.created_at) < now - ORPHAN_AFTER,
            )
        )
    ).all()
    for generation in orphans:
        # Running: the call may have been paid, the estimate is counted as
        # spent (as when the task crashes). Queued: never sent.
        was_running = generation.status == GenerationStatus.RUNNING.value
        finish_generation(
            generation, GenerationStatus.FAILED, error_code="ai.unavailable"
        )
        if was_running:
            generation.cost_usd = generation.estimated_usd
        session.add(generation)
    if orphans:
        await session.commit()
        logger.warning("AI writing: %d orphaned generation(s) closed", len(orphans))
    return len(orphans)


async def poll_open_batches(
    session: AsyncSession, now: datetime | None = None
) -> dict[str, Any]:
    """One tick of the poller (see the module's docstring)."""
    now = now or datetime.now(UTC)
    stale = (
        await session.exec(
            select(col(AiBatch.id)).where(
                col(AiBatch.status) == BatchStatus.BUILDING.value,
                col(AiBatch.created_at) < now - BUILDING_TIMEOUT,
            )
        )
    ).all()
    for batch_id in stale:
        await _fail_building(session, batch_id, "ai.queue_failed")
    batches = (
        await session.exec(
            select(AiBatch)
            .where(col(AiBatch.status) == BatchStatus.SUBMITTED.value)
            .order_by(col(AiBatch.submitted_at))
        )
    ).all()
    collected = 0
    if batches:
        try:
            api = client.get_client()
        except client.AiNotConfigured:
            # The key was removed while batches ran: they wait for it.
            api = None
        if api is not None:
            for batch in batches:
                done = await poll_batch(session, api, batch)
                if done.status != BatchStatus.SUBMITTED.value:
                    collected += 1
    stuck = await _alert_stuck(session, now)
    orphans = await _close_orphans(session, now)
    return {
        "status": "ok",
        "open": len(batches),
        "collected": collected,
        "stuck": stuck,
        "stale": len(stale),
        "orphans": orphans,
    }


async def ai_poll_batches(_ctx: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
    """ARQ cron (every 10 minutes): collect the batches that ended."""
    from app.core.db import engine

    async with AsyncSession(engine) as session:
        return await poll_open_batches(session)


def get_ai_batch_cron_jobs() -> list[Any]:
    """Every 10 minutes (minute 3, 13, …: off the hour's crowd); cheap when
    nothing is open (one query)."""
    from arq import cron

    return [
        cron(
            ai_poll_batches,  # type: ignore[arg-type]
            minute={3, 13, 23, 33, 43, 53},
            second=20,
            name="ai_poll_batches",
        )
    ]


# --------------------------------------------------------------------------
# Admin actions


def batch_not_found(batch_id: uuid.UUID) -> AppError:
    return AppError(
        code="ai.batch.not_found",
        status_code=404,
        message="Batch not found.",
        details={"batch_id": str(batch_id)},
    )


async def get_batch(session: AsyncSession, batch_id: uuid.UUID) -> AiBatch:
    batch = await session.get(AiBatch, batch_id)
    if batch is None:
        raise batch_not_found(batch_id)
    return batch


async def cancel_batch(session: AsyncSession, batch: AiBatch, actor: User) -> AiBatch:
    """Stop a batch: not sent yet → closed at once; sent → Anthropic is asked
    to cancel and the poller closes it (the items already done are kept and
    paid)."""
    if batch.status == BatchStatus.BUILDING.value:
        sending = (
            await session.exec(
                select(func.count())
                .select_from(AiGeneration)
                .where(col(AiGeneration.batch_id) == batch.id)
            )
        ).one()
        if sending:
            # Its items are being sent right now: cancel it once submitted.
            raise AppError(
                code="ai.batch.running",
                status_code=409,
                message="This batch is still running.",
                details={"batch_id": str(batch.id), "status": batch.status},
            )
        await _fail_building(session, batch.id, "ai.batch_canceled")
        await session.refresh(batch)
        batch.status = BatchStatus.CANCELED.value
        batch.cancel_requested_at = datetime.now(UTC)
        session.add(batch)
        await session.commit()
        await session.refresh(batch)
    elif batch.status == BatchStatus.SUBMITTED.value:
        if batch.cancel_requested_at is None:
            try:
                await client.get_client().messages.batches.cancel(
                    batch.anthropic_batch_id
                )
            except client.AiNotConfigured as exc:
                raise AppError(
                    code="ai.not_configured",
                    status_code=503,
                    message="AI writing is not configured on the server (ANTHROPIC_API_KEY).",
                    details={},
                ) from exc
            except client.BATCH_ERRORS as exc:
                raise AppError(
                    code="ai.unavailable",
                    status_code=503,
                    message="The AI service is unavailable for now. Try again later.",
                    details={"reason": client.batch_error_code(exc)},
                ) from exc
            batch.cancel_requested_at = datetime.now(UTC)
            session.add(batch)
            await session.commit()
            await session.refresh(batch)
    else:
        raise AppError(
            code="ai.batch.closed",
            status_code=409,
            message="This batch is already finished.",
            details={"batch_id": str(batch.id), "status": batch.status},
        )
    await audit.record(
        session=session,
        event="ai.batch.canceled",
        actor_id=actor.id,
        details={"batch": str(batch.id)},
    )
    await session.refresh(batch)
    return batch


async def resubmit_failed(
    session: AsyncSession, batch: AiBatch, actor: User
) -> tuple[BatchPlan, AiBatch]:
    """A new batch of the items that failed, expired or were canceled."""
    if batch.status in (BatchStatus.BUILDING.value, BatchStatus.SUBMITTED.value):
        raise AppError(
            code="ai.batch.running",
            status_code=409,
            message="This batch is still running.",
            details={"batch_id": str(batch.id), "status": batch.status},
        )
    ids = list(
        dict.fromkeys(
            (
                await session.exec(
                    select(col(AiGeneration.entity_id))
                    .where(
                        col(AiGeneration.batch_id) == batch.id,
                        col(AiGeneration.status).in_(RESUBMITTABLE),
                    )
                    .order_by(col(AiGeneration.created_at))
                )
            ).all()
        )
    )
    if not ids:
        raise AppError(
            code="ai.batch.nothing_to_resubmit",
            status_code=409,
            message="No failed item to send again in this batch.",
            details={"batch_id": str(batch.id)},
        )
    original = BatchSelection.model_validate(batch.selection)
    if batch.task == AiTask.TRANSLATE.value:
        selection = BatchSelection(
            entity_type=original.entity_type or "product", entity_ids=ids
        )
    else:
        selection = BatchSelection(
            product_ids=ids, include_locked=original.include_locked
        )
    return await create_batch(session, selection, actor, task=batch.task)


__all__ = [
    "BUILDING_TIMEOUT",
    "FAILED_ALERT_SHARE",
    "RESUBMITTABLE",
    "SKIP_REASONS",
    "TRANSLATION_SKIP_REASONS",
    "plan_translation_batch",
    "STUCK_AFTER",
    "SUBMIT_TASK_NAME",
    "BatchPlan",
    "ai_batch_submit_task",
    "ai_poll_batches",
    "batch_model",
    "cancel_batch",
    "collect_results",
    "create_batch",
    "get_ai_batch_cron_jobs",
    "get_batch",
    "plan_batch",
    "poll_batch",
    "poll_open_batches",
    "recount",
    "resubmit_failed",
    "submit_batch",
]
