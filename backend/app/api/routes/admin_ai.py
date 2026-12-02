"""Admin endpoints of the AI writing (module « ai_writing », superuser).

A draft is asked (``POST /admin/ai/generations``, 202: it is written in the
background), followed (``GET /admin/ai/generations/{id}``, polled by the
admin), then reviewed field by field (``…/drafts/{id}/accept`` or
``…/reject``). Nothing reaches a public column without the accept call.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import col, select

from app.api.deps import CurrentSuperUser, SessionDep, module_required
from app.core.errors import AppError
from app.core.rate_limit import hit_rate_limit
from app.features.ai_writing import budget, costs
from app.features.ai_writing.apply import accept_draft, get_draft, reject_draft
from app.features.ai_writing.facts import cited_facts
from app.features.ai_writing.models import AiDraft, AiGeneration
from app.features.ai_writing.run import (
    interactive_model,
    load_entity,
    load_sheet,
    request_generation,
)
from app.features.ai_writing.schemas import (
    DraftAccept,
    DraftPage,
    DraftPublic,
    FactLine,
    GenerationCreate,
    GenerationPublic,
)

router = APIRouter(
    prefix="/admin/ai",
    tags=["admin-ai"],
    dependencies=[Depends(module_required("ai_writing"))],
)

#: Drafts asked per administrator and hour.
REQUESTS_PER_HOUR = 60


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


@router.get("/drafts", response_model=DraftPage)
async def list_drafts(
    session: SessionDep,
    _user: CurrentSuperUser,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    status: str | None = None,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
) -> DraftPage:
    """The review queue (newest first)."""
    conditions = []
    if entity_type:
        conditions.append(col(AiDraft.entity_type) == entity_type)
    if entity_id is not None:
        conditions.append(col(AiDraft.entity_id) == entity_id)
    if status:
        conditions.append(col(AiDraft.status) == status)
    total = (
        await session.exec(select(func.count()).select_from(AiDraft).where(*conditions))
    ).one()
    rows = (
        await session.exec(
            select(AiDraft)
            .where(*conditions)
            .order_by(col(AiDraft.created_at).desc())
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()
    return DraftPage(
        items=[_draft_public(d) for d in rows], total=int(total), page=page, size=size
    )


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
