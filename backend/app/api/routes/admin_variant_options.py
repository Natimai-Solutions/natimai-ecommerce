"""Back office of the reference list of the variant options.

GET    /admin/variant-options                               — options and values,
                                                              with their usage
POST   /admin/variant-options                               — new option (“Colour”)
PATCH  /admin/variant-options/{id}                          — rename, translate, colour
PUT    /admin/variant-options/order                         — order of the options
DELETE /admin/variant-options/{id}                          — delete an unused option
POST   /admin/variant-options/{id}/merge                    — merge into another option
POST   /admin/variant-options/{id}/values                   — new value (“Black”)
PATCH  /admin/variant-options/{id}/values/{value_id}        — rename, translate, swatch
PUT    /admin/variant-options/{id}/values/order             — order of the values
DELETE /admin/variant-options/{id}/values/{value_id}        — delete an unused value
POST   /admin/variant-options/{id}/values/{value_id}/merge  — merge into another value

Renaming or merging rewrites the text the variants store (and their name
when it was made up of their options); invoices and quotes keep the text
they froze.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field
from sqlmodel import col, func, select

from app.api.deps import CurrentSuperUser, SessionDep
from app.core.content_i18n import (
    VARIANT_OPTION_FIELDS,
    VARIANT_OPTION_VALUE_FIELDS,
    InvalidTranslations,
    clean_translations,
)
from app.core.errors import AppError
from app.features.product.models.variant_option import (
    SWATCH_PATTERN,
    VariantOption,
    VariantOptionPublic,
    VariantOptionsPublic,
    VariantOptionValue,
    VariantOptionValuePublic,
)
from app.features.product.services.variant_options import (
    clean,
    fold,
    merge_key,
    rename_key,
    rename_value,
    rewrite_variants,
    usage_counts,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/variant-options", tags=["admin-variant-options"])


class VariantOptionWrite(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    is_color: bool = False
    translations: dict[str, dict[str, Any]] | None = None


class VariantOptionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    is_color: bool | None = None
    translations: dict[str, dict[str, Any]] | None = None


class VariantOptionValueWrite(BaseModel):
    value: str = Field(min_length=1, max_length=60)
    swatch: str | None = Field(default=None, pattern=SWATCH_PATTERN)
    translations: dict[str, dict[str, Any]] | None = None


class VariantOptionValueUpdate(BaseModel):
    value: str | None = Field(default=None, min_length=1, max_length=60)
    swatch: str | None = Field(default=None, pattern=SWATCH_PATTERN)
    translations: dict[str, dict[str, Any]] | None = None


class VariantOptionOrderBody(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class VariantOptionMergeBody(BaseModel):
    target_id: uuid.UUID


class VariantOptionMergeResult(BaseModel):
    target: VariantOptionPublic
    rewritten_variants: int


# -- helpers --------------------------------------------------------------------


def _translations(
    incoming: dict[str, dict[str, Any]],
    previous: dict[str, dict[str, Any]] | None,
    source: dict[str, Any],
    fields: tuple[str, ...],
) -> dict[str, dict[str, Any]]:
    try:
        return clean_translations(
            incoming, previous=previous, source_values=source, fields=fields
        )
    except InvalidTranslations as exc:
        raise AppError(
            code="variant_option.translations.invalid",
            status_code=400,
            message="Invalid translations.",
            details={"field": "translations"},
        ) from exc


async def _option(session: SessionDep, option_id: uuid.UUID) -> VariantOption:
    option = await session.get(VariantOption, option_id)
    if option is None:
        raise AppError(
            code="variant_option.not_found",
            status_code=404,
            message="Option not found.",
            details={"option_id": str(option_id)},
        )
    return option


async def _value(
    session: SessionDep, option: VariantOption, value_id: uuid.UUID
) -> VariantOptionValue:
    value = await session.get(VariantOptionValue, value_id)
    if value is None or value.option_id != option.id:
        raise AppError(
            code="variant_option.value.not_found",
            status_code=404,
            message="Option value not found.",
            details={"value_id": str(value_id)},
        )
    return value


async def _check_name(
    session: SessionDep, name: str, own_id: uuid.UUID | None = None
) -> None:
    rows = (await session.exec(select(VariantOption))).all()
    if any(fold(o.name) == fold(name) and o.id != own_id for o in rows):
        raise AppError(
            code="variant_option.name.conflict",
            status_code=409,
            message="An option with this name already exists.",
            details={"field": "name"},
        )


async def _values_of(
    session: SessionDep, option_id: uuid.UUID
) -> list[VariantOptionValue]:
    return list(
        (
            await session.exec(
                select(VariantOptionValue)
                .where(col(VariantOptionValue.option_id) == option_id)
                .order_by(
                    col(VariantOptionValue.position), col(VariantOptionValue.value)
                )
            )
        ).all()
    )


async def _check_value(
    session: SessionDep,
    option_id: uuid.UUID,
    text: str,
    own_id: uuid.UUID | None = None,
) -> None:
    if any(
        fold(v.value) == fold(text) and v.id != own_id
        for v in await _values_of(session, option_id)
    ):
        raise AppError(
            code="variant_option.value.conflict",
            status_code=409,
            message="This option already has this value.",
            details={"field": "value"},
        )


async def _public(session: SessionDep, option: VariantOption) -> VariantOptionPublic:
    by_name, by_value = await usage_counts(session)
    return _to_public(option, await _values_of(session, option.id), by_name, by_value)


def _to_public(
    option: VariantOption,
    values: list[VariantOptionValue],
    by_name: dict[str, int],
    by_value: dict[tuple[str, str], int],
) -> VariantOptionPublic:
    return VariantOptionPublic(
        id=option.id,
        name=option.name,
        position=option.position,
        is_color=option.is_color,
        translations=dict(option.translations or {}),
        usage=by_name.get(option.name, 0),
        values=[
            VariantOptionValuePublic(
                id=v.id,
                value=v.value,
                position=v.position,
                swatch=v.swatch,
                translations=dict(v.translations or {}),
                usage=by_value.get((option.name, v.value), 0),
            )
            for v in values
        ],
    )


def _touch(row: VariantOption | VariantOptionValue) -> None:
    row.updated_at = datetime.now(UTC)


# -- options --------------------------------------------------------------------


@router.get("", response_model=VariantOptionsPublic)
async def list_variant_options(
    session: SessionDep, _current_user: CurrentSuperUser
) -> VariantOptionsPublic:
    """Every option with its values, in display order, and their usage."""
    options = (
        await session.exec(
            select(VariantOption).order_by(
                col(VariantOption.position), col(VariantOption.name)
            )
        )
    ).all()
    values = (
        await session.exec(
            select(VariantOptionValue).order_by(
                col(VariantOptionValue.position), col(VariantOptionValue.value)
            )
        )
    ).all()
    by_option: dict[uuid.UUID, list[VariantOptionValue]] = {}
    for value in values:
        by_option.setdefault(value.option_id, []).append(value)
    by_name, by_value = await usage_counts(session)
    data = [_to_public(o, by_option.get(o.id, []), by_name, by_value) for o in options]
    return VariantOptionsPublic(data=data, count=len(data))


@router.post("", response_model=VariantOptionPublic, status_code=201)
async def create_variant_option(
    payload: VariantOptionWrite, session: SessionDep, _current_user: CurrentSuperUser
) -> VariantOptionPublic:
    """A new option, placed last."""
    name = clean(payload.name)
    await _check_name(session, name)
    last = (await session.exec(select(func.max(VariantOption.position)))).one()
    option = VariantOption(
        name=name,
        is_color=payload.is_color,
        position=(last + 1) if last is not None else 0,
        translations=_translations(
            payload.translations or {}, None, {"name": name}, VARIANT_OPTION_FIELDS
        ),
    )
    session.add(option)
    await session.commit()
    await session.refresh(option)
    logger.info("Variant option created: %s (%s)", option.id, name)
    return await _public(session, option)


@router.put("/order", response_model=VariantOptionsPublic)
async def order_variant_options(
    payload: VariantOptionOrderBody, session: SessionDep, current_user: CurrentSuperUser
) -> VariantOptionsPublic:
    """Options in the given order (ids not listed keep theirs, after)."""
    options = (await session.exec(select(VariantOption))).all()
    rank = {option_id: i for i, option_id in enumerate(payload.ids)}
    ordered = sorted(
        options, key=lambda o: (rank.get(o.id, len(rank)), o.position, o.name)
    )
    for position, option in enumerate(ordered):
        option.position = position
        session.add(option)
    await session.commit()
    return await list_variant_options(session, current_user)


@router.patch("/{option_id}", response_model=VariantOptionPublic)
async def update_variant_option(
    option_id: uuid.UUID,
    payload: VariantOptionUpdate,
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> VariantOptionPublic:
    """Rename (the variants follow), translate, mark as a colour."""
    option = await _option(session, option_id)
    fields = payload.model_dump(exclude_unset=True)
    old_name = option.name
    if fields.get("name") is not None:
        name = clean(fields["name"])
        if name != old_name:
            await _check_name(session, name, option.id)
            await rewrite_variants(session, rename_key(old_name, name))
            option.name = name
    if fields.get("is_color") is not None:
        option.is_color = fields["is_color"]
    if "translations" in fields or option.name != old_name:
        option.translations = _translations(
            fields["translations"] or {}
            if "translations" in fields
            else dict(option.translations or {}),
            option.translations,
            {"name": option.name},
            VARIANT_OPTION_FIELDS,
        )
    _touch(option)
    session.add(option)
    await session.commit()
    await session.refresh(option)
    return await _public(session, option)


@router.delete("/{option_id}", status_code=204)
async def delete_variant_option(
    option_id: uuid.UUID, session: SessionDep, _current_user: CurrentSuperUser
) -> Response:
    """Delete an option no variant uses (its values go with it)."""
    option = await _option(session, option_id)
    by_name, _ = await usage_counts(session)
    count = by_name.get(option.name, 0)
    if count:
        raise AppError(
            code="variant_option.in_use",
            status_code=409,
            message=(
                "This option is still used by {count} variant(s): merge it into "
                "another one instead."
            ),
            details={"count": count},
        )
    await session.delete(option)
    await session.commit()
    return Response(status_code=204)


@router.post("/{option_id}/merge", response_model=VariantOptionMergeResult)
async def merge_variant_option(
    option_id: uuid.UUID,
    payload: VariantOptionMergeBody,
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> VariantOptionMergeResult:
    """« Couleurs » into « Couleur »: the variants take the target's name,
    the source's values join the target's (one spelling per value), the
    source goes away."""
    if payload.target_id == option_id:
        raise AppError(
            code="variant_option.merge.same",
            status_code=400,
            message="An option or a value cannot be merged into itself.",
            details={},
        )
    source = await _option(session, option_id)
    target = await _option(session, payload.target_id)
    target_values = await _values_of(session, target.id)
    mapping: dict[str, str] = {}
    next_position = max((v.position for v in target_values), default=-1) + 1
    for value in await _values_of(session, source.id):
        same = next(
            (v for v in target_values if fold(v.value) == fold(value.value)), None
        )
        if same is not None:
            mapping[value.value] = same.value
            await session.delete(value)
        else:
            value.option_id = target.id
            value.position = next_position
            next_position += 1
            session.add(value)
    rewritten = await rewrite_variants(
        session, merge_key(source.name, target.name, mapping)
    )
    await session.delete(source)
    _touch(target)
    session.add(target)
    await session.commit()
    await session.refresh(target)
    logger.info(
        "Variant option merged: %s into %s (%s variants)",
        option_id,
        target.id,
        rewritten,
    )
    return VariantOptionMergeResult(
        target=await _public(session, target), rewritten_variants=rewritten
    )


# -- values ---------------------------------------------------------------------


@router.post("/{option_id}/values", response_model=VariantOptionPublic, status_code=201)
async def create_variant_option_value(
    option_id: uuid.UUID,
    payload: VariantOptionValueWrite,
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> VariantOptionPublic:
    """A new value of the option, placed last."""
    option = await _option(session, option_id)
    text = clean(payload.value)
    await _check_value(session, option.id, text)
    values = await _values_of(session, option.id)
    value = VariantOptionValue(
        option_id=option.id,
        value=text,
        swatch=payload.swatch.upper() if payload.swatch else None,
        position=max((v.position for v in values), default=-1) + 1,
        translations=_translations(
            payload.translations or {},
            None,
            {"value": text},
            VARIANT_OPTION_VALUE_FIELDS,
        ),
    )
    session.add(value)
    _touch(option)
    session.add(option)
    await session.commit()
    await session.refresh(option)
    return await _public(session, option)


@router.put("/{option_id}/values/order", response_model=VariantOptionPublic)
async def order_variant_option_values(
    option_id: uuid.UUID,
    payload: VariantOptionOrderBody,
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> VariantOptionPublic:
    """The option's values in the given order (ids not listed after)."""
    option = await _option(session, option_id)
    rank = {value_id: i for i, value_id in enumerate(payload.ids)}
    values = await _values_of(session, option.id)
    ordered = sorted(
        values, key=lambda v: (rank.get(v.id, len(rank)), v.position, v.value)
    )
    for position, value in enumerate(ordered):
        value.position = position
        session.add(value)
    await session.commit()
    await session.refresh(option)
    return await _public(session, option)


@router.patch("/{option_id}/values/{value_id}", response_model=VariantOptionPublic)
async def update_variant_option_value(
    option_id: uuid.UUID,
    value_id: uuid.UUID,
    payload: VariantOptionValueUpdate,
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> VariantOptionPublic:
    """Rename (the variants follow), translate, set the swatch."""
    option = await _option(session, option_id)
    value = await _value(session, option, value_id)
    fields = payload.model_dump(exclude_unset=True)
    old = value.value
    if fields.get("value") is not None:
        text = clean(fields["value"])
        if text != old:
            await _check_value(session, option.id, text, value.id)
            await rewrite_variants(session, rename_value(option.name, old, text))
            value.value = text
    if "swatch" in fields:
        value.swatch = fields["swatch"].upper() if fields["swatch"] else None
    if "translations" in fields or value.value != old:
        value.translations = _translations(
            fields["translations"] or {}
            if "translations" in fields
            else dict(value.translations or {}),
            value.translations,
            {"value": value.value},
            VARIANT_OPTION_VALUE_FIELDS,
        )
    _touch(value)
    session.add(value)
    await session.commit()
    await session.refresh(option)
    return await _public(session, option)


@router.delete("/{option_id}/values/{value_id}", status_code=204)
async def delete_variant_option_value(
    option_id: uuid.UUID,
    value_id: uuid.UUID,
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> Response:
    """Delete a value no variant uses."""
    option = await _option(session, option_id)
    value = await _value(session, option, value_id)
    _, by_value = await usage_counts(session)
    count = by_value.get((option.name, value.value), 0)
    if count:
        raise AppError(
            code="variant_option.value.in_use",
            status_code=409,
            message=(
                "This value is still used by {count} variant(s): merge it into "
                "another one instead."
            ),
            details={"count": count},
        )
    await session.delete(value)
    await session.commit()
    return Response(status_code=204)


@router.post("/{option_id}/values/{value_id}/merge", response_model=VariantOptionPublic)
async def merge_variant_option_value(
    option_id: uuid.UUID,
    value_id: uuid.UUID,
    payload: VariantOptionMergeBody,
    session: SessionDep,
    _current_user: CurrentSuperUser,
) -> VariantOptionPublic:
    """« noir » into « Noir »: the variants take the target's spelling and
    the source goes away."""
    if payload.target_id == value_id:
        raise AppError(
            code="variant_option.merge.same",
            status_code=400,
            message="An option or a value cannot be merged into itself.",
            details={},
        )
    option = await _option(session, option_id)
    source = await _value(session, option, value_id)
    target = await _value(session, option, payload.target_id)
    await rewrite_variants(
        session, rename_value(option.name, source.value, target.value)
    )
    await session.delete(source)
    await session.commit()
    await session.refresh(option)
    return await _public(session, option)
