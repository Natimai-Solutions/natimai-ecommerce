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

from app.api.deps import (
    CurrentAiRequester,
    CurrentSuperUser,
    SessionDep,
    module_required,
)
from app.core import runtime_settings
from app.core.errors import AppError
from app.core.rate_limit import hit_rate_limit
from app.features.ai_writing import batches, budget, costs, translate, web_research
from app.features.ai_writing.apply import accept_draft, get_draft, reject_draft
from app.features.ai_writing.facts import cited_facts
from app.features.ai_writing.image_assist import preview_image
from app.features.ai_writing.models import (
    OPEN_GENERATION_STATUSES,
    AiBatch,
    AiDraft,
    AiGeneration,
    AiTask,
    DraftStatus,
    FieldState,
)
from app.features.ai_writing.registry import (
    IMAGE_ADVICE_TASK,
    IMAGE_TASKS,
    adapters,
    find_adapter,
)
from app.features.ai_writing.run import (
    interactive_model,
    load_entity,
    load_sheet,
    request_ask,
    resolve,
    wanted_fields,
    web_plan,
)
from app.features.ai_writing.schemas import (
    AdviceResult,
    AiPreview,
    AiUsage,
    BatchCreate,
    BatchCreated,
    BatchDetail,
    BatchEstimate,
    BatchItem,
    BatchPage,
    BatchPublic,
    BatchSkipped,
    BlogAssistResult,
    ContentType,
    DraftAccept,
    DraftPage,
    DraftPublic,
    FactLine,
    GenerationCreate,
    GenerationPublic,
    PreviewImage,
    TranslationTodo,
    TranslationTodoPage,
    UsageLine,
)
from app.features.media.service import public_base_url
from app.features.product.models.brand import BrandHighlight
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
        public.instructions = generation.instructions
        public.human_facts = generation.human_facts
    entity = await load_entity(session, draft.entity_type, draft.entity_id)
    if draft.kind == "translate":
        return await _translation_detail(session, draft, public, entity)
    sheet = None
    if entity is not None:
        try:
            sheet = await load_sheet(
                session,
                draft.entity_type,
                entity,
                # The H lines the draft may cite.
                human_facts=generation.human_facts if generation else None,
                # And the W lines read on the brand's website.
                options=generation.options if generation else None,
                # And the shop's instructions (C1).
                instructions=generation.instructions if generation else None,
            )
        except LookupError:  # a selection line whose product went
            sheet = None
    if sheet is not None:
        public.current_values = {f: sheet.current.get(f) for f in draft.fields}
        ids = {i for ids in draft.facts_used.values() for i in ids}
        public.facts = [
            FactLine(id=f.id, label=f.label, value=f.value, source=f.source, url=f.url)
            for f in cited_facts(sheet, ids)
        ]
        public.facts_changed = sheet.digest != draft.facts_digest and bool(
            draft.facts_digest
        )
    return public


async def _translation_detail(
    session: SessionDep, draft: AiDraft, public: DraftPublic, entity: Any
) -> DraftPublic:
    """A translation draft: the French as it is now, the translation as it
    is now, « the French changed since » when it did."""
    if entity is None:
        return public
    try:
        source = await translate.load_source(
            session, draft.entity_type, entity, draft.lang
        )
    except LookupError:  # a selection line whose product went
        return public
    public.source_values = dict(source.texts)
    public.current_values = {f: source.current.get(f) for f in draft.fields}
    public.facts_changed = bool(draft.facts_digest) and (
        source.digest != draft.facts_digest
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


@router.get("/content-types", response_model=list[ContentType])
async def content_types(current_user: CurrentAiRequester) -> list[ContentType]:
    """What the AI help offers on each content type, for the current user
    (the admin's button and panel read it; a type this user may ask nothing
    of is left out)."""
    out: list[ContentType] = []
    for adapter in adapters():
        described = ContentType.model_validate(adapter.describe(current_user))
        if described.can_request or described.translatable:
            out.append(described)
    return out


@router.post("/preview", response_model=AiPreview)
async def preview(
    session: SessionDep, current_user: CurrentAiRequester, payload: GenerationCreate
) -> AiPreview:
    """What a request would send (the whitelisted facts) and cost, and what
    is left of the month's budget: no call, no journal, no reservation."""
    superuser = bool(current_user.is_superuser)
    ask = resolve(payload)
    adapter = ask.adapter
    if not adapter.can_request(current_user, ask.mode):
        raise _superuser_required(current_user)
    model, _effort = await interactive_model(session)
    entity = await adapter.load(session, ask.entity_id)
    if entity is None:
        raise adapter.not_found(ask.entity_id)
    sheet = None
    missing: list[str] = []
    insufficient = False
    image_tokens = 0
    shown_images: list[PreviewImage] = []
    external = 0
    web_domain: str | None = None
    if ask.task in IMAGE_TASKS:
        planned = await preview_image(
            session,
            ask,
            current_user,
            model,
            # ``MEDIA_PUBLIC_BASE_URL`` (the API's own origin in development).
            public_base_url(),
        )
        sheet = planned["sheet"]
        estimated = planned["estimated"]
        read, written = planned["input_tokens"], planned["output_tokens"]
        image_tokens = planned["image_tokens"]
        shown_images = [PreviewImage.model_validate(i) for i in planned["images"]]
        external = planned["images_external"]
    elif ask.mode == "translate":
        adapter.check_translate(entity)
        try:
            source = await translate.load_source(
                session, adapter.entity_type, entity, translate.target_lang(ask.lang)
            )
        except LookupError as exc:
            raise adapter.not_found(ask.entity_id) from exc
        if not source.texts:
            missing = ["nothing_to_translate"]
        read, written = costs.TRANSLATION_INPUT_TOKENS, costs.TRANSLATION_OUTPUT_TOKENS
        estimated = costs.translation_estimate(model, batch=False)
    elif ask.mode == "advise":
        sheet, estimated, (read, written) = await adapter.preview_advice(
            session, ask, current_user, model
        )
    else:
        adapter.check_fill(entity)
        wanted_fields(adapter, entity, ask.fields)
        try:
            sheet = await adapter.sheet(session, entity, human_facts=ask.human_facts)
        except LookupError as exc:
            raise adapter.not_found(ask.entity_id) from exc
        min_facts = int(await runtime_settings.get("ai_min_facts", session) or 0)
        missing = adapter.missing(sheet, min_facts)
        insufficient = adapter.thin_data(sheet, min_facts) and not ask.force
        read, written = adapter.estimate_input(sheet)
        estimated = costs.estimate(model, input_tokens=read, output_tokens=written)
        plan = await web_plan(session, adapter, entity)
        if plan is not None:
            web_domain = plan[1]
            estimated += web_research.estimate(plan[2])
    current = await budget.state(session)
    left = max(Decimal(0), current.budget - current.committed)
    return AiPreview(
        entity_type=adapter.entity_type,
        mode=ask.mode,
        advice_kind=ask.advice_kind,
        task=ask.task,
        facts=[
            FactLine(id=f.id, label=f.label, value=f.value)
            for f in (sheet.facts if sheet else [])
        ],
        human_facts=[
            FactLine(id=f.id, label=f.label, value=f.value)
            for f in (sheet.human if sheet else [])
        ],
        missing=missing,
        insufficient_data=insufficient,
        input_tokens=read,
        output_tokens=written,
        image_tokens=image_tokens,
        images=shown_images,
        images_external=external,
        estimated_usd=estimated if superuser else None,
        budget_left_usd=left if superuser else None,
        budget_reached=not insufficient and estimated > left,
        web_domain=web_domain,
    )


def _superuser_required(user: Any) -> AppError:
    return AppError(
        code="auth.superuser.required",
        status_code=403,
        message="Administrator access required.",
        details={"user_id": str(user.id)},
    )


def _generation_public(
    generation: AiGeneration, *, superuser: bool
) -> GenerationPublic:
    """A generation as the API shows it: an advice's answer included (the
    blog assist's in both shapes); no amount for the editorial roles (they
    only learn « budget reached »)."""
    public = GenerationPublic.model_validate(generation, from_attributes=True)
    adapter = find_adapter(generation.entity_type)
    if generation.result is not None and generation.task == IMAGE_ADVICE_TASK:
        # The image help's answer has one shape whatever the type.
        public.advice = AdviceResult.model_validate(generation.result)
    elif (
        generation.result is not None
        and adapter is not None
        and adapter.mode_of(generation.task) == "advise"
    ):
        public.advice = adapter.advice_result(generation.result)
        if generation.task == AiTask.BLOG_ASSIST.value:
            public.assist = BlogAssistResult.model_validate(generation.result)
    if not superuser:
        public.estimated_usd = None
        public.cost_usd = None
    return public


def _check_rate(user_id: uuid.UUID) -> Any:
    return hit_rate_limit(
        f"ai:generate:{user_id}", limit=REQUESTS_PER_HOUR, window_seconds=3600
    )


@router.post("/generations", response_model=GenerationPublic, status_code=202)
async def create_generation(
    session: SessionDep, current_user: CurrentAiRequester, payload: GenerationCreate
) -> GenerationPublic:
    """Ask for a draft or an advice: budget reserved, written in the
    background. Who may ask what is the content type's (``can_request``):
    the editorial roles get the blog advice (on an article they may edit);
    everything else is for the superusers."""
    # Read before any commit (the user row expires with it).
    superuser = bool(current_user.is_superuser)
    ask = resolve(payload)
    if not ask.adapter.can_request(current_user, ask.mode):
        raise _superuser_required(current_user)
    if await _check_rate(current_user.id):
        raise AppError(
            code="ai.rate_limited",
            status_code=429,
            message="Too many AI requests: try again in a moment.",
            details={"window_seconds": 3600},
        )
    try:
        generation = await request_ask(session, ask, current_user)
    except AppError as exc:
        if exc.code == "ai.budget_exceeded" and not superuser:
            # The editorial roles never see an amount: the code alone.
            exc.details = {}
        raise
    return _generation_public(generation, superuser=superuser)


@router.get("/generations/{generation_id}", response_model=GenerationPublic)
async def read_generation(
    session: SessionDep, current_user: CurrentAiRequester, generation_id: uuid.UUID
) -> GenerationPublic:
    """A generation and, once finished, its draft (or a blog assist's
    answer). The editorial roles read only their own blog assists."""
    superuser = bool(current_user.is_superuser)
    generation = await session.get(AiGeneration, generation_id)
    if generation is not None and not superuser:
        adapter = find_adapter(generation.entity_type)
        if (
            adapter is None
            or generation.requested_by_id != current_user.id
            or not adapter.can_request(current_user, adapter.mode_of(generation.task))
        ):
            generation = None
    if generation is None:
        raise AppError(
            code="ai.generation.not_found",
            status_code=404,
            message="Generation not found.",
            details={"generation_id": str(generation_id)},
        )
    public = _generation_public(generation, superuser=superuser)
    draft = (
        await session.exec(
            select(AiDraft)
            .where(AiDraft.generation_id == generation.id)
            # An alternative text gives two drafts: the French one first.
            .order_by(col(AiDraft.kind) == "translate", col(AiDraft.created_at).desc())
        )
    ).first()
    if draft is not None:
        public.draft = await _draft_detail(session, draft)
    return public


async def _entity_labels(
    session: SessionDep, pairs: Sequence[tuple[str, uuid.UUID]]
) -> dict[uuid.UUID, str]:
    """The names shown in the review queue and a batch's items (one query
    per content type: the adapter's ``labels``)."""
    by_type: dict[str, set[uuid.UUID]] = {}
    for entity_type, entity_id in pairs:
        by_type.setdefault(entity_type, set()).add(entity_id)
    labels: dict[uuid.UUID, str] = {}
    for entity_type, ids in by_type.items():
        adapter = find_adapter(entity_type)
        if adapter is not None:
            labels.update(await adapter.labels(session, list(ids)))
    return labels


async def _labels(
    session: SessionDep, drafts: Sequence[AiDraft]
) -> dict[uuid.UUID, str]:
    return await _entity_labels(session, [(d.entity_type, d.entity_id) for d in drafts])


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
    kind: str | None = Query(default=None, pattern="^(write|translate)$"),
    lang: str | None = Query(default=None, max_length=8),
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
    if kind:
        conditions.append(col(AiDraft.kind) == kind)
    if lang:
        conditions.append(col(AiDraft.lang) == lang.lower())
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
    done_id = done.id
    generation_id: uuid.UUID | None = None
    error: str | None = None
    if payload.translate and done.kind == "write":
        # « Proposer aussi l'anglais »: the accept stands whatever happens
        # to the translation (budget reached, queue down: said, not raised).
        generation_id, error = await translate.queue_after_accept(
            session, done, current_user
        )
        done = await get_draft(session, done_id)
    public = await _draft_detail(session, done)
    public.translation_generation_id = generation_id
    public.translation_error = error
    return public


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
            select(AiGeneration, AiDraft.id, AiDraft.status)
            .join(
                AiDraft,
                col(AiDraft.generation_id) == col(AiGeneration.id),
                isouter=True,
            )
            .where(col(AiGeneration.batch_id) == batch.id)
            .order_by(col(AiGeneration.created_at), col(AiGeneration.id))
        )
    ).all()
    labels = await _entity_labels(
        session, [(g.entity_type, g.entity_id) for g, _, _ in rows]
    )
    detail.items = [
        BatchItem(
            generation_id=generation.id,
            entity_type=generation.entity_type,
            entity_id=generation.entity_id,
            entity_label=labels.get(generation.entity_id),
            status=generation.status,
            error_code=generation.error_code,
            cost_usd=generation.cost_usd,
            draft_id=draft_id,
            draft_status=draft_status,
        )
        for generation, draft_id, draft_status in rows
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
# Translations (lot 4)


@router.get("/translations", response_model=TranslationTodoPage)
async def list_translations(
    session: SessionDep,
    _user: CurrentSuperUser,
    entity_type: str | None = Query(default=None, max_length=32),
    status: str | None = Query(default=None, pattern="^(missing|stale)$"),
    lang: str | None = Query(default=None, max_length=8),
    q: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=300),
) -> TranslationTodoPage:
    """What is left to translate: every text whose translation is missing
    or stale (the French changed since), by type, with the drafts waiting
    and the translations being written."""
    target = translate.target_lang(lang)
    todos = await translate.translation_todos(session, target)
    counts = Counter(t.entity_type for t in todos)
    needle = (q or "").strip().lower()
    shown = [
        t
        for t in todos
        if (not entity_type or t.entity_type == entity_type)
        and (not status or t.status == status)
        and (not needle or needle in t.label.lower())
    ]
    chunk = shown[(page - 1) * size : page * size]
    ids = [t.entity_id for t in chunk]
    pending: dict[tuple[str, uuid.UUID], uuid.UUID] = {}
    running: set[tuple[str, uuid.UUID]] = set()
    if ids:
        for draft_id, kind, entity_id in (
            await session.exec(
                select(
                    col(AiDraft.id), col(AiDraft.entity_type), col(AiDraft.entity_id)
                ).where(
                    col(AiDraft.entity_id).in_(ids),
                    col(AiDraft.kind) == "translate",
                    col(AiDraft.lang) == target,
                    col(AiDraft.status) == DraftStatus.PROPOSED.value,
                )
            )
        ).all():
            pending[(kind, entity_id)] = draft_id
        for kind, entity_id in (
            await session.exec(
                select(
                    col(AiGeneration.entity_type), col(AiGeneration.entity_id)
                ).where(
                    col(AiGeneration.entity_id).in_(ids),
                    col(AiGeneration.task) == AiTask.TRANSLATE.value,
                    col(AiGeneration.status).in_(OPEN_GENERATION_STATUSES),
                )
            )
        ).all():
            running.add((kind, entity_id))
    return TranslationTodoPage(
        items=[
            TranslationTodo(
                entity_type=t.entity_type,
                entity_id=t.entity_id,
                label=t.label,
                lang=target,
                status=t.status,
                pending_draft_id=pending.get((t.entity_type, t.entity_id)),
                in_progress=(t.entity_type, t.entity_id) in running,
            )
            for t in chunk
        ],
        total=len(shown),
        page=page,
        size=size,
        counts={kind: counts[kind] for kind in translate.TODO_TYPES},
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
