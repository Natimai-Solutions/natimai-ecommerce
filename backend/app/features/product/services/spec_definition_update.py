"""Updating a characteristic's definition (``PUT /admin/spec-definitions``).

The admin's edit and the acceptance of an AI translation of its label (lot
6) go through :func:`apply_spec_definition_update`: the translations
validated and stamped against the French label (``label_fr``) they
translate. The route queues the re-projection of the products afterwards.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import status as http_status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import (
    SPEC_DEFINITION_FIELDS,
    InvalidTranslations,
    clean_translations,
)
from app.core.errors import AppError
from app.features.product.models.spec_definition import SpecDefinition
from app.features.product.services.category_guard import (
    ensure_not_mirror,
    scope_ids,
)


def spec_translations(
    data: dict[str, Any], *, previous: dict[str, Any] | None, source: dict[str, Any]
) -> dict[str, Any]:
    """Validated, stamped translations of the label (R9 / T3)."""
    try:
        return clean_translations(
            data.get("translations"),
            previous=previous,
            source_values=source,
            fields=SPEC_DEFINITION_FIELDS,
        )
    except InvalidTranslations as exc:
        raise AppError(
            code="spec_definition.translations.invalid",
            status_code=http_status.HTTP_400_BAD_REQUEST,
            message="Invalid translations.",
        ) from exc


async def apply_spec_definition_update(
    session: AsyncSession, spec: SpecDefinition, changed: dict[str, Any]
) -> SpecDefinition:
    """Write ``changed`` (the PUT payload's set fields) on ``spec``;
    commits and refreshes."""
    changed = dict(changed)
    if changed.get("category_ids"):
        await ensure_not_mirror(
            session, scope_ids(changed["category_ids"]), field="category_ids"
        )
    if "translations" in changed:
        source = {"label_fr": changed.get("label_fr", spec.label_fr)}
        changed["translations"] = spec_translations(
            changed, previous=spec.translations, source=source
        )
    for field, value in changed.items():
        setattr(spec, field, value)
    spec.updated_at = datetime.now(UTC)

    session.add(spec)
    await session.commit()
    await session.refresh(spec)
    return spec


__all__ = ["apply_spec_definition_update", "spec_translations"]
