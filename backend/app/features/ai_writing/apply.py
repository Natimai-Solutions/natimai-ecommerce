"""Accepting or rejecting a draft: the only path from a draft to a column.

Accepting is reviewing. Each field kept is checked again (a blocking issue →
422 ``ai.draft.field_blocked``: the human edits it, then it is checked
again); a column changed since the generation → 409 ``ai.draft.conflict``
unless the human accepts anyway (``force``). The product is written through
:func:`apply_product_update`, the same path as a manual edit: the field is
locked against the supplier sync and Icecat, the long description cleaned.
A brand sheet and a « Notre sélection » line are written field by field
(:mod:`app.features.product.services.brand_update`): only the fields kept,
the others and the translations untouched. Lot 6: each content type's
adapter says which fields a draft may carry and saves them (``save``).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.errors import AppError
from app.core.i18n import default_locale
from app.features.ai_writing.facts import add_shop_instructions
from app.features.ai_writing.models import (
    AiDraft,
    AiGeneration,
    DraftStatus,
    FieldState,
)
from app.features.ai_writing.registry import find_adapter, get_adapter
from app.features.ai_writing.run import load_entity, not_found
from app.features.ai_writing.validate import blocking, check_field
from app.features.ai_writing.web_research import add_web_facts, stored_web_facts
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


def _normalise(field: str, value: Any, *, is_list: bool | None = None) -> Any:
    if is_list if is_list is not None else field == "features":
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
    adapter = find_adapter(draft.entity_type)
    if adapter is None or not adapter.task or draft.lang != default_locale():
        raise AppError(
            code="ai.task.unsupported",
            status_code=400,
            message="This kind of draft is not available yet.",
            details={"task": draft.entity_type, "lang": draft.lang},
        )
    specs = {f.name: f for f in adapter.fields}
    kept = {
        field: _normalise(field, value, is_list=specs[field].list_)
        for field, value in values.items()
        if field in draft.fields and field in specs and value is not None
    }
    kept = {f: v for f, v in kept.items() if v}
    if not kept:
        raise AppError(
            code="ai.draft.nothing_accepted",
            status_code=400,
            message="Keep at least one field, or reject the draft.",
            details={"draft_id": str(draft.id)},
        )
    entity = await adapter.load_for_save(session, draft.entity_id)
    # A legal page is never written by a draft (its slug may have changed).
    adapter.check_fill(entity)
    # The facts the human typed for the generation still support the text
    # (a warranty on a brand page, a compatibility…).
    human_facts = None
    instructions = None
    web_facts: list[dict[str, Any]] = []
    if draft.generation_id is not None:
        generation = await session.get(AiGeneration, draft.generation_id)
        if generation is not None:
            human_facts = generation.human_facts
            # What the shop stated in its instructions (an OS list…).
            instructions = generation.instructions
            # And what its reading of the brand's website found (W lines).
            web_facts = stored_web_facts(generation.options)
    try:
        sheet = await adapter.sheet(session, entity, human_facts=human_facts)
    except LookupError as exc:  # a selection line whose product went
        raise adapter.not_found(entity.id) from exc
    add_shop_instructions(sheet, instructions)
    add_web_facts(sheet, web_facts)
    for field, value in kept.items():
        issues = check_field(
            field,
            value,
            sheet,
            lang=draft.lang,
            spec=adapter.field(field),
            service_claims=adapter.service_claims,
        )
        if blocking(issues):
            raise AppError(
                code="ai.draft.field_blocked",
                status_code=422,
                message="The field “{field}” must be edited before it is accepted.",
                details={"field": field},
            )
    for issue in adapter.extra_checks(kept, sheet):
        if issue.blocking:
            # A legal marker removed from a page, whatever the field says.
            raise AppError(
                code="ai.draft.field_blocked",
                status_code=422,
                message="The field “{field}” must be edited before it is accepted.",
                details={"field": issue.field},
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

    # The same service as a manual edit (the adapter's ``save``).
    await adapter.save(session, entity, kept, actor)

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
    get_adapter(draft.entity_type).check_translate(entity)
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
