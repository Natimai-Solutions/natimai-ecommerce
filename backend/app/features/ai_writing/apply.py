"""Accepting or rejecting a draft: the only path from a draft to a column.

Accepting is reviewing. Each field kept is checked again (a blocking issue →
422 ``ai.draft.field_blocked``: the human edits it, then it is checked
again); a column changed since the generation → 409 ``ai.draft.conflict``
unless the human accepts anyway (``force``). The product is written through
:func:`apply_product_update`, the same path as a manual edit: the field is
locked against the supplier sync and Icecat, the long description cleaned.
A brand sheet and a « Notre sélection » line are written field by field
(:mod:`app.features.product.services.brand_update`): only the fields kept,
the others and the translations untouched.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.core.i18n import default_locale
from app.features.ai_writing.facts import FactSheet
from app.features.ai_writing.models import (
    AiDraft,
    AiGeneration,
    DraftStatus,
    FieldState,
)
from app.features.ai_writing.run import load_entity, load_sheet, not_found
from app.features.ai_writing.schemas import DRAFT_FIELDS
from app.features.ai_writing.validate import blocking, check_field
from app.features.product.models.product import ProductUpdate
from app.features.product.services.brand_update import (
    update_brand_texts,
    update_highlight_texts,
)
from app.features.product.services.product_update import (
    apply_product_update,
    read_product,
)
from app.features.system import audit
from app.features.user.models.user import User


async def get_draft(session: AsyncSession, draft_id: uuid.UUID) -> AiDraft:
    draft = await session.get(AiDraft, draft_id)
    if draft is None:
        raise AppError(
            code="ai.draft.not_found",
            status_code=404,
            message="Draft not found.",
            details={"draft_id": str(draft_id)},
        )
    await session.refresh(draft)  # the audit entry committed
    return draft


def _require_open(draft: AiDraft) -> None:
    if draft.status != DraftStatus.PROPOSED.value:
        raise AppError(
            code="ai.draft.closed",
            status_code=409,
            message="This draft was already reviewed or replaced.",
            details={"draft_id": str(draft.id), "status": draft.status},
        )


def _normalise(field: str, value: Any) -> Any:
    if field == "features":
        items = value if isinstance(value, list) else str(value or "").splitlines()
        return [str(v).strip() for v in items if str(v).strip()]
    return str(value or "").strip()


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, list) or isinstance(b, list):
        return [str(x).strip() for x in (a or [])] == [
            str(x).strip() for x in (b or [])
        ]
    return str(a or "").strip() == str(b or "").strip()


async def accept_draft(
    session: AsyncSession,
    draft: AiDraft,
    values: dict[str, Any],
    *,
    force: bool,
    actor: User,
) -> AiDraft:
    """Write the fields kept (``values``: final text, ``None`` = ignored)."""
    _require_open(draft)
    if draft.kind == "translate":
        return await accept_translation(
            session, draft, values, force=force, actor=actor
        )
    # The product update commits (which expires every loaded row): read
    # what is needed afterwards now.
    actor_id, actor_email = actor.id, actor.email
    draft_id = draft.id
    proposed = dict(draft.fields)
    allowed = DRAFT_FIELDS.get(draft.entity_type)
    if allowed is None or draft.lang != default_locale():
        raise AppError(
            code="ai.task.unsupported",
            status_code=400,
            message="This kind of draft is not available yet.",
            details={"task": draft.entity_type, "lang": draft.lang},
        )
    kept = {
        field: _normalise(field, value)
        for field, value in values.items()
        if field in draft.fields and field in allowed and value is not None
    }
    kept = {f: v for f, v in kept.items() if v}
    if not kept:
        raise AppError(
            code="ai.draft.nothing_accepted",
            status_code=400,
            message="Keep at least one field, or reject the draft.",
            details={"draft_id": str(draft.id)},
        )
    if draft.entity_type == "product":
        entity: Any = await read_product(session, draft.entity_id)
    else:
        entity = await load_entity(session, draft.entity_type, draft.entity_id)
        if entity is None:
            raise not_found(draft.entity_type, draft.entity_id)
    # The facts the human typed for the generation still support the text
    # (a warranty on a brand page, a compatibility…).
    human_facts = None
    if draft.generation_id is not None:
        generation = await session.get(AiGeneration, draft.generation_id)
        human_facts = generation.human_facts if generation is not None else None
    sheet = await _sheet(session, draft.entity_type, entity, human_facts)
    for field, value in kept.items():
        if blocking(check_field(field, value, sheet, lang=draft.lang)):
            raise AppError(
                code="ai.draft.field_blocked",
                status_code=422,
                message="The field “{field}” must be edited before it is accepted.",
                details={"field": field},
            )
    if not force:
        for field in kept:
            if not _same(getattr(entity, field, None), draft.base_values.get(field)):
                raise AppError(
                    code="ai.draft.conflict",
                    status_code=409,
                    message="The field “{field}” changed since the draft was written.",
                    details={"field": field},
                )

    if draft.entity_type == "product":
        await apply_product_update(session, entity, ProductUpdate(**kept), actor)
    elif draft.entity_type == "brand":
        await update_brand_texts(session, entity, kept)
    else:
        await update_highlight_texts(session, entity, kept)

    return await _close_accepted(
        session,
        draft_id,
        proposed,
        kept,
        actor_id=actor_id,
        actor_email=actor_email,
        force=force,
    )


async def _close_accepted(
    session: AsyncSession,
    draft_id: uuid.UUID,
    proposed: dict[str, Any],
    kept: dict[str, Any],
    *,
    actor_id: uuid.UUID,
    actor_email: str,
    force: bool,
) -> AiDraft:
    """Record what the human kept, edited and ignored; audit it."""
    states: dict[str, str] = {}
    for field, proposal in proposed.items():
        if field not in kept:
            states[field] = FieldState.IGNORED.value
        elif _same(kept[field], proposal):
            states[field] = FieldState.ACCEPTED.value
        else:
            states[field] = FieldState.EDITED.value
    draft = await get_draft(session, draft_id)
    draft.field_states = states
    draft.status = (
        DraftStatus.ACCEPTED.value
        if len(kept) == len(proposed)
        else DraftStatus.PARTIALLY_ACCEPTED.value
    )
    draft.reviewed_by_id = actor_id
    draft.reviewed_at = datetime.now(UTC)
    session.add(draft)
    await session.commit()
    await session.refresh(draft)
    await audit.record(
        session=session,
        event="ai.draft.accepted",
        actor_id=actor_id,
        actor_email=actor_email,
        details={
            "draft": str(draft.id),
            "entity": f"{draft.entity_type}:{draft.entity_id}",
            "kind": draft.kind,
            "lang": draft.lang,
            "fields": sorted(kept),
            "edited": sorted(
                f for f, s in states.items() if s == FieldState.EDITED.value
            ),
            "forced": force,
        },
    )
    await session.refresh(draft)  # the audit entry committed
    return draft


async def accept_translation(
    session: AsyncSession,
    draft: AiDraft,
    values: dict[str, Any],
    *,
    force: bool,
    actor: User,
) -> AiDraft:
    """Write the kept fields of a translation draft into
    ``translations[lang]`` (fresh digest: a person reviewed it).

    Refused with 409 ``ai.draft.conflict`` when the French changed since the
    draft — even with ``force``: the English would read « up to date » with
    a text it does not translate. A blocking issue (a price, a contact the
    French does not have, a length) → 422 ``ai.draft.field_blocked``.
    """
    from app.features.ai_writing.translate import load_source, write_translation
    from app.features.ai_writing.validate import check_translation

    actor_id, actor_email = actor.id, actor.email
    draft_id, lang = draft.id, draft.lang
    proposed = dict(draft.fields)
    base = dict(draft.base_values)
    digest = draft.facts_digest
    if lang == default_locale():
        raise AppError(
            code="ai.task.unsupported",
            status_code=400,
            message="This kind of draft is not available yet.",
            details={"task": "translate", "lang": lang},
        )
    kept = {
        field: _normalise(field, value)
        for field, value in values.items()
        if field in proposed and value is not None
    }
    kept = {f: v for f, v in kept.items() if v}
    if not kept:
        raise AppError(
            code="ai.draft.nothing_accepted",
            status_code=400,
            message="Keep at least one field, or reject the draft.",
            details={"draft_id": str(draft_id)},
        )
    entity = await load_entity(session, draft.entity_type, draft.entity_id)
    if entity is None:
        raise not_found(draft.entity_type, draft.entity_id)
    try:
        source = await load_source(session, draft.entity_type, entity, lang)
    except LookupError as exc:
        raise not_found(draft.entity_type, draft.entity_id) from exc
    for field in [*base, *(f for f in source.texts if f not in base)]:
        if not _same(source.texts.get(field), base.get(field)):
            raise AppError(
                code="ai.draft.conflict",
                status_code=409,
                message="The field “{field}” changed since the draft was written.",
                details={"field": field, "source_changed": True},
            )
    if digest and digest != source.digest:
        raise AppError(
            code="ai.draft.conflict",
            status_code=409,
            message="The field “{field}” changed since the draft was written.",
            details={"field": "_source", "source_changed": True},
        )
    for field, value in kept.items():
        issues = check_translation(
            draft.entity_type,
            field,
            value,
            source.texts.get(field),
            source.glossary,
            lang=lang,
        )
        if blocking(issues):
            raise AppError(
                code="ai.draft.field_blocked",
                status_code=422,
                message="The field “{field}” must be edited before it is accepted.",
                details={"field": field},
            )
    await write_translation(session, source, kept, actor)
    return await _close_accepted(
        session,
        draft_id,
        proposed,
        kept,
        actor_id=actor_id,
        actor_email=actor_email,
        force=force,
    )


async def _sheet(
    session: AsyncSession, entity_type: str, entity: Any, human_facts: str | None
) -> FactSheet:
    try:
        return await load_sheet(session, entity_type, entity, human_facts=human_facts)
    except LookupError as exc:  # a selection line whose product went
        raise not_found(entity_type, entity.id) from exc


async def reject_draft(
    session: AsyncSession, draft: AiDraft, *, actor: User
) -> AiDraft:
    _require_open(draft)
    actor_id, actor_email = actor.id, actor.email
    draft.status = DraftStatus.REJECTED.value
    draft.field_states = dict.fromkeys(draft.fields, FieldState.IGNORED.value)
    draft.reviewed_by_id = actor_id
    draft.reviewed_at = datetime.now(UTC)
    session.add(draft)
    await session.commit()
    await session.refresh(draft)
    await audit.record(
        session=session,
        event="ai.draft.rejected",
        actor_id=actor_id,
        actor_email=actor_email,
        details={
            "draft": str(draft.id),
            "entity": f"{draft.entity_type}:{draft.entity_id}",
        },
    )
    await session.refresh(draft)  # the audit entry committed
    return draft


__all__ = ["accept_draft", "accept_translation", "get_draft", "reject_draft"]
