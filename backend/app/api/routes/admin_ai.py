"""Admin endpoints of the AI writing (module « ai_writing », superuser).

A draft is asked (``POST /admin/ai/generations``, 202: it is written in the
background), followed (``GET /admin/ai/generations/{id}``, polled by the
admin), then reviewed field by field (``…/drafts/{id}/accept`` or
``…/reject``). Nothing reaches a public column without the accept call.

Lot 3: catalogue batches (``/admin/ai/batches``: estimate, send, follow,
cancel, resubmit the failed items), the month's usage (``/admin/ai/usage``)
and the review queue's filters (task, brand, category, warning, batch).
"""

from __future__ import annotations

import statistics
import uuid
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import col, select

from app.api.deps import CurrentSuperUser, SessionDep, module_required
from app.core import runtime_settings
from app.core.errors import AppError
from app.core.rate_limit import hit_rate_limit
from app.features.ai_writing import batches, budget, costs
from app.features.ai_writing.apply import accept_draft, get_draft, reject_draft
from app.features.ai_writing.facts import cited_facts
from app.features.ai_writing.models import (
    AiBatch,
    AiDraft,
    AiGeneration,
    DraftStatus,
    FieldState,
)
from app.features.ai_writing.run import (
    interactive_model,
    load_entity,
    load_sheet,
    request_generation,
)
from app.features.ai_writing.schemas import (
    AiUsage,
    BatchCreate,
    BatchCreated,
    BatchDetail,
    BatchEstimate,
    BatchItem,
    BatchPage,
    BatchPublic,
    BatchSkipped,
    DraftAccept,
    DraftPage,
    DraftPublic,
    FactLine,
    GenerationCreate,
    GenerationPublic,
    UsageLine,
)
from app.features.product.models.brand import Brand, BrandHighlight
from app.features.product.models.product import Product
from app.features.product.services.category_tree import (
    product_in_category_condition,
)

router = APIRouter(
    prefix="/admin/ai",
    tags=["admin-ai"],
    dependencies=[Depends(module_required("ai_writing"))],
)

#: Drafts asked per administrator and hour.
REQUESTS_PER_HOUR = 60
#: Batches sent per administrator and hour.
BATCHES_PER_HOUR = 10


class AiEstimate(BaseModel):
    """What one more draft would cost, and where the month stands (USD)."""

    model: str
    effort: str
    estimated_usd: Decimal
    spent_usd: Decimal
    reserved_usd: Decimal
    budget_usd: Decimal


def _draft_public(draft: AiDraft) -> DraftPublic:
    return DraftPublic.model_validate(draft, from_attributes=True)


async def _draft_detail(session: SessionDep, draft: AiDraft) -> DraftPublic:
    public = _draft_public(draft)
    generation = (
        await session.get(AiGeneration, draft.generation_id)
        if draft.generation_id is not None
        else None
    )
    if generation is not None:
        public.model_served = generation.model_served
        public.cost_usd = generation.cost_usd
    entity = await load_entity(session, draft.entity_type, draft.entity_id)
    sheet = None
    if entity is not None:
        try:
            sheet = await load_sheet(
                session,
                draft.entity_type,
                entity,
                # The H lines the draft may cite.
                human_facts=generation.human_facts if generation else None,
            )
        except LookupError:  # a selection line whose product went
            sheet = None
    if sheet is not None:
        public.current_values = {f: sheet.current.get(f) for f in draft.fields}
        ids = {i for ids in draft.facts_used.values() for i in ids}
        public.facts = [
            FactLine(id=f.id, label=f.label, value=f.value)
            for f in cited_facts(sheet, ids)
        ]
        public.facts_changed = sheet.digest != draft.facts_digest and bool(
            draft.facts_digest
        )
    return public


@router.get("/estimate", response_model=AiEstimate)
async def ai_estimate(session: SessionDep, _user: CurrentSuperUser) -> AiEstimate:
    model, effort = await interactive_model(session)
    current = await budget.state(session)
    return AiEstimate(
        model=model,
        effort=effort,
        estimated_usd=costs.estimate(model),
        spent_usd=current.spent,
        reserved_usd=current.reserved,
        budget_usd=current.budget,
    )


@router.post("/generations", response_model=GenerationPublic, status_code=202)
async def create_generation(
    session: SessionDep, current_user: CurrentSuperUser, payload: GenerationCreate
) -> GenerationPublic:
    """Ask for a draft: budget reserved, written in the background."""
    if await hit_rate_limit(
        f"ai:generate:{current_user.id}", limit=REQUESTS_PER_HOUR, window_seconds=3600
    ):
        raise AppError(
            code="ai.rate_limited",
            status_code=429,
            message="Too many AI requests: try again in a moment.",
            details={"window_seconds": 3600},
        )
    generation = await request_generation(session, payload, current_user)
    return GenerationPublic.model_validate(generation, from_attributes=True)


@router.get("/generations/{generation_id}", response_model=GenerationPublic)
async def read_generation(
    session: SessionDep, _user: CurrentSuperUser, generation_id: uuid.UUID
) -> GenerationPublic:
    generation = await session.get(AiGeneration, generation_id)
    if generation is None:
        raise AppError(
            code="ai.generation.not_found",
            status_code=404,
            message="Generation not found.",
            details={"generation_id": str(generation_id)},
        )
    public = GenerationPublic.model_validate(generation, from_attributes=True)
    draft = (
        await session.exec(
            select(AiDraft)
            .where(AiDraft.generation_id == generation.id)
            .order_by(col(AiDraft.created_at).desc())
        )
    ).first()
    if draft is not None:
        public.draft = await _draft_detail(session, draft)
    return public


async def _labels(
    session: SessionDep, drafts: Sequence[AiDraft]
) -> dict[uuid.UUID, str]:
    """The names shown in the review queue (one query per kind)."""
    by_type: dict[str, set[uuid.UUID]] = {}
    for draft in drafts:
        by_type.setdefault(draft.entity_type, set()).add(draft.entity_id)
    labels: dict[uuid.UUID, str] = {}
    if ids := by_type.get("product"):
        rows = (
            await session.exec(
                select(col(Product.id), col(Product.name)).where(
                    col(Product.id).in_(ids)
                )
            )
        ).all()
        labels.update(dict(rows))
    if ids := by_type.get("brand"):
        rows = (
            await session.exec(
                select(col(Brand.id), col(Brand.name)).where(col(Brand.id).in_(ids))
            )
        ).all()
        labels.update(dict(rows))
    if ids := by_type.get("brand_highlight"):
        rows = (
            await session.exec(
                select(col(BrandHighlight.id), col(Product.name))
                .join(Product, col(Product.id) == col(BrandHighlight.product_id))
                .where(col(BrandHighlight.id).in_(ids))
            )
        ).all()
        labels.update(dict(rows))
    return labels


async def _tasks(
    session: SessionDep, drafts: Sequence[AiDraft]
) -> dict[uuid.UUID, str]:
    ids = {d.generation_id for d in drafts if d.generation_id is not None}
    if not ids:
        return {}
    rows = (
        await session.exec(
            select(col(AiGeneration.id), col(AiGeneration.task)).where(
                col(AiGeneration.id).in_(ids)
            )
        )
    ).all()
    return dict(rows)


@router.get("/drafts", response_model=DraftPage)
async def list_drafts(
    session: SessionDep,
    _user: CurrentSuperUser,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    status: str | None = None,
    task: str | None = None,
    brand_id: uuid.UUID | None = None,
    category_id: uuid.UUID | None = None,
    warning: str | None = Query(
        default=None,
        max_length=64,
        description="A checker code, or « blocking » for any blocking warning",
    ),
    batch_id: uuid.UUID | None = None,
    oldest_first: bool = False,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
) -> DraftPage:
    """The review queue (newest first unless ``oldest_first``)."""
    conditions: list[Any] = []
    if entity_type:
        conditions.append(col(AiDraft.entity_type) == entity_type)
    if entity_id is not None:
        conditions.append(col(AiDraft.entity_id) == entity_id)
    if status:
        conditions.append(col(AiDraft.status) == status)
    if task or batch_id is not None:
        generations = select(col(AiGeneration.id))
        if task:
            generations = generations.where(col(AiGeneration.task) == task)
        if batch_id is not None:
            generations = generations.where(col(AiGeneration.batch_id) == batch_id)
        conditions.append(col(AiDraft.generation_id).in_(generations))
    if brand_id is not None:
        conditions.append(
            or_(
                (col(AiDraft.entity_type) == "brand")
                & (col(AiDraft.entity_id) == brand_id),
                (col(AiDraft.entity_type) == "product")
                & col(AiDraft.entity_id).in_(
                    select(col(Product.id)).where(col(Product.brand_id) == brand_id)
                ),
                (col(AiDraft.entity_type) == "brand_highlight")
                & col(AiDraft.entity_id).in_(
                    select(col(BrandHighlight.id)).where(
                        col(BrandHighlight.brand_id) == brand_id
                    )
                ),
            )
        )
    if category_id is not None:
        conditions.append(col(AiDraft.entity_type) == "product")
        conditions.append(
            col(AiDraft.entity_id).in_(
                select(col(Product.id)).where(
                    product_in_category_condition(category_id)
                )
            )
        )
    if warning:
        wanted: dict[str, Any] = (
            {"blocking": True} if warning == "blocking" else {"code": warning}
        )
        warnings: Any = col(AiDraft.warnings)
        conditions.append(warnings.cast(JSONB).contains([wanted]))
    total = (
        await session.exec(select(func.count()).select_from(AiDraft).where(*conditions))
    ).one()
    order = (
        col(AiDraft.created_at).asc()
        if oldest_first
        else col(AiDraft.created_at).desc()
    )
    rows = (
        await session.exec(
            select(AiDraft)
            .where(*conditions)
            .order_by(order, col(AiDraft.id))
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()
    labels = await _labels(session, rows)
    tasks = await _tasks(session, rows)
    items = []
    for draft in rows:
        public = _draft_public(draft)
        public.entity_label = labels.get(draft.entity_id)
        public.task = tasks.get(draft.generation_id) if draft.generation_id else None
        items.append(public)
    return DraftPage(items=items, total=int(total), page=page, size=size)


@router.get("/pending", response_model=list[uuid.UUID])
async def pending_entities(
    session: SessionDep,
    _user: CurrentSuperUser,
    entity_type: str = "product",
    entity_id: list[uuid.UUID] = Query(default_factory=list, max_length=200),
) -> list[uuid.UUID]:
    """Which of the given entities have a draft waiting (the list badges)."""
    if not entity_id:
        return []
    rows = (
        await session.exec(
            select(col(AiDraft.entity_id))
            .where(
                col(AiDraft.entity_type) == entity_type,
                col(AiDraft.entity_id).in_(entity_id),
                col(AiDraft.status) == DraftStatus.PROPOSED.value,
            )
            .distinct()
        )
    ).all()
    return list(rows)


@router.get("/drafts/{draft_id}", response_model=DraftPublic)
async def read_draft(
    session: SessionDep, _user: CurrentSuperUser, draft_id: uuid.UUID
) -> DraftPublic:
    """A draft with the current texts and the facts it cites."""
    draft = await get_draft(session, draft_id)
    if draft.opened_at is None:
        # Review time is measured from the first opening.
        draft.opened_at = datetime.now(UTC)
        session.add(draft)
        await session.commit()
        await session.refresh(draft)
    return await _draft_detail(session, draft)


@router.post("/drafts/{draft_id}/accept", response_model=DraftPublic)
async def accept(
    session: SessionDep,
    current_user: CurrentSuperUser,
    draft_id: uuid.UUID,
    payload: DraftAccept,
) -> DraftPublic:
    """Write the fields kept (final text, edited or not) to the product."""
    draft = await get_draft(session, draft_id)
    done = await accept_draft(
        session, draft, payload.fields, force=payload.force, actor=current_user
    )
    return await _draft_detail(session, done)


@router.post("/drafts/{draft_id}/reject", response_model=DraftPublic)
async def reject(
    session: SessionDep, current_user: CurrentSuperUser, draft_id: uuid.UUID
) -> DraftPublic:
    draft = await get_draft(session, draft_id)
    return _draft_public(await reject_draft(session, draft, actor=current_user))


# --------------------------------------------------------------------------
# Catalogue batches (lot 3)


async def _estimate(session: SessionDep, plan: batches.BatchPlan) -> BatchEstimate:
    current = await budget.state(session)
    return BatchEstimate(
        items=len(plan.items),
        skipped=BatchSkipped(**plan.skipped),
        model=plan.model,
        effort=plan.effort,
        max_items=plan.max_items,
        estimated_usd=plan.estimated_usd,
        translation_usd=plan.translation_usd,
        spent_usd=current.spent,
        reserved_usd=current.reserved,
        budget_usd=current.budget,
        fits_budget=current.committed + plan.estimated_usd <= current.budget,
    )


async def _batch_public(session: SessionDep, batch: AiBatch) -> BatchPublic:
    public = BatchPublic.model_validate(batch, from_attributes=True)
    rows = (
        await session.exec(
            select(col(AiGeneration.status), func.count())
            .where(col(AiGeneration.batch_id) == batch.id)
            .group_by(col(AiGeneration.status))
        )
    ).all()
    public.resubmittable = sum(int(n) for s, n in rows if s in batches.RESUBMITTABLE)
    public.pending_drafts = int(
        (
            await session.exec(
                select(func.count())
                .select_from(AiDraft)
                .join(AiGeneration, col(AiGeneration.id) == col(AiDraft.generation_id))
                .where(
                    col(AiGeneration.batch_id) == batch.id,
                    col(AiDraft.status) == DraftStatus.PROPOSED.value,
                )
            )
        ).one()
    )
    return public


@router.post("/batches", response_model=BatchCreated)
async def create_batch(
    session: SessionDep, current_user: CurrentSuperUser, payload: BatchCreate
) -> BatchCreated:
    """Estimate a catalogue batch (``dry_run``) or send it (the estimate is
    reserved against the monthly budget, the batch is built and sent in the
    background)."""
    if payload.dry_run:
        plan = await batches.plan_batch(session, payload.selection, task=payload.task)
        return BatchCreated(estimate=await _estimate(session, plan))
    if await hit_rate_limit(
        f"ai:batch:{current_user.id}", limit=BATCHES_PER_HOUR, window_seconds=3600
    ):
        raise AppError(
            code="ai.rate_limited",
            status_code=429,
            message="Too many AI requests: try again in a moment.",
            details={"window_seconds": 3600},
        )
    plan, batch = await batches.create_batch(
        session, payload.selection, current_user, task=payload.task
    )
    return BatchCreated(
        estimate=await _estimate(session, plan),
        batch=await _batch_public(session, batch),
    )


@router.get("/batches", response_model=BatchPage)
async def list_batches(
    session: SessionDep,
    _user: CurrentSuperUser,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
) -> BatchPage:
    total = (await session.exec(select(func.count()).select_from(AiBatch))).one()
    rows = (
        await session.exec(
            select(AiBatch)
            .order_by(col(AiBatch.created_at).desc())
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()
    return BatchPage(
        items=[await _batch_public(session, b) for b in rows],
        total=int(total),
        page=page,
        size=size,
    )


@router.get("/batches/{batch_id}", response_model=BatchDetail)
async def read_batch(
    session: SessionDep, _user: CurrentSuperUser, batch_id: uuid.UUID
) -> BatchDetail:
    """A batch with its items (product, outcome, cost, draft)."""
    batch = await batches.get_batch(session, batch_id)
    detail = BatchDetail(**(await _batch_public(session, batch)).model_dump())
    rows = (
        await session.exec(
            select(AiGeneration, Product.name, AiDraft.id, AiDraft.status)
            .join(Product, col(Product.id) == col(AiGeneration.entity_id), isouter=True)
            .join(
                AiDraft,
                col(AiDraft.generation_id) == col(AiGeneration.id),
                isouter=True,
            )
            .where(col(AiGeneration.batch_id) == batch.id)
            .order_by(col(AiGeneration.created_at), col(AiGeneration.id))
        )
    ).all()
    detail.items = [
        BatchItem(
            generation_id=generation.id,
            entity_id=generation.entity_id,
            entity_label=name,
            status=generation.status,
            error_code=generation.error_code,
            cost_usd=generation.cost_usd,
            draft_id=draft_id,
            draft_status=draft_status,
        )
        for generation, name, draft_id, draft_status in rows
    ]
    return detail


@router.post("/batches/{batch_id}/cancel", response_model=BatchPublic)
async def cancel_batch(
    session: SessionDep, current_user: CurrentSuperUser, batch_id: uuid.UUID
) -> BatchPublic:
    batch = await batches.get_batch(session, batch_id)
    done = await batches.cancel_batch(session, batch, current_user)
    return await _batch_public(session, done)


@router.post("/batches/{batch_id}/resubmit-failed", response_model=BatchCreated)
async def resubmit_failed(
    session: SessionDep, current_user: CurrentSuperUser, batch_id: uuid.UUID
) -> BatchCreated:
    """A new batch of the items that failed, expired or were canceled."""
    batch = await batches.get_batch(session, batch_id)
    plan, created = await batches.resubmit_failed(session, batch, current_user)
    return BatchCreated(
        estimate=await _estimate(session, plan),
        batch=await _batch_public(session, created),
    )


# --------------------------------------------------------------------------
# Usage


def _lines(rows: Sequence[Any]) -> list[UsageLine]:
    return [
        UsageLine(key=str(key or "—"), count=int(n), cost_usd=Decimal(str(cost or 0)))
        for key, n, cost in rows
    ]


@router.get("/usage", response_model=AiUsage)
async def ai_usage(session: SessionDep, _user: CurrentSuperUser) -> AiUsage:
    """The month's spending (UTC calendar month, as the invoice) and the
    review measures: edit rate and median review time."""
    since = budget.month_start()
    current = await budget.state(session)
    month = col(AiGeneration.created_at) >= since
    cost = func.coalesce(func.sum(AiGeneration.cost_usd), 0)

    async def breakdown(column: Any) -> list[UsageLine]:
        rows = (
            await session.exec(
                select(column, func.count(), cost)
                .where(month)
                .group_by(column)
                .order_by(cost.desc())
            )
        ).all()
        return _lines(rows)

    served = func.coalesce(
        col(AiGeneration.model_served), col(AiGeneration.model_requested)
    )
    pending = (
        await session.exec(
            select(func.count())
            .select_from(AiDraft)
            .where(col(AiDraft.status) == DraftStatus.PROPOSED.value)
        )
    ).one()
    reviewed = (
        await session.exec(
            select(AiDraft).where(
                col(AiDraft.reviewed_at) >= since,
                col(AiDraft.status).in_(
                    [
                        DraftStatus.ACCEPTED.value,
                        DraftStatus.PARTIALLY_ACCEPTED.value,
                        DraftStatus.REJECTED.value,
                    ]
                ),
            )
        )
    ).all()
    states: Counter[str] = Counter()
    durations: list[float] = []
    for draft in reviewed:
        states.update((draft.field_states or {}).values())
        if draft.opened_at is not None and draft.reviewed_at is not None:
            durations.append((draft.reviewed_at - draft.opened_at).total_seconds())
    accepted = states[FieldState.ACCEPTED.value]
    edited = states[FieldState.EDITED.value]
    alert_pct = await runtime_settings.get("ai_budget_alert_pct", session)
    return AiUsage(
        month=budget.month_label(),
        spent_usd=current.spent,
        reserved_usd=current.reserved,
        budget_usd=current.budget,
        alert_pct=int(alert_pct or 80),
        by_task=await breakdown(col(AiGeneration.task)),
        by_model=await breakdown(served),
        by_mode=await breakdown(col(AiGeneration.mode)),
        drafts_pending=int(pending),
        drafts_reviewed=len(reviewed),
        fields_accepted=accepted,
        fields_edited=edited,
        edit_rate=(edited / (accepted + edited)) if accepted + edited else None,
        median_review_seconds=statistics.median(durations) if durations else None,
    )
