"""Characteristic labels (« Mémoire vive »): translation only (lot 6, step
2). Nothing is written in French by the AI: the label is the shop's; its
English is proposed from it, reviewed and saved through
``spec_definition_update`` (the admin's own ``PUT`` path), then the products
are re-projected as after a manual edit.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import SPEC_DEFINITION_FIELDS
from app.features.ai_writing.adapters._text import TextAdapter
from app.features.product.models.spec_definition import SpecDefinition
from app.features.product.services.spec_definition_update import (
    apply_spec_definition_update,
)
from app.features.product.services.spec_projection import (
    enqueue_reproject_product_specs,
)
from app.features.user.models.user import User

logger = logging.getLogger(__name__)


class SpecDefinitionAdapter(TextAdapter):
    entity_type = "spec_definition"
    task = ""
    modes = ()
    fields = ()
    translation_fields = SPEC_DEFINITION_FIELDS
    not_found_code = "spec_definition.not_found"
    not_found_message = "Specification not found."
    model = SpecDefinition
    subject = "a characteristic's label"

    async def save_translations(
        self,
        session: AsyncSession,
        entity: Any,
        translations: dict[str, Any],
        actor: User,
    ) -> None:
        await apply_spec_definition_update(
            session, entity, {"translations": translations}
        )
        try:
            await enqueue_reproject_product_specs(category_id=None)
        except Exception:  # noqa: BLE001 - as the route: re-projection can be run by hand
            logger.info("Spec re-projection not queued after a label translation")

    async def source_label(self, session: AsyncSession, entity: Any) -> str:
        del session
        return str(entity.label_fr or entity.key)

    async def glossary_terms(
        self, session: AsyncSession, entity: Any
    ) -> list[str | None]:
        del session
        return [entity.unit]


__all__ = ["SpecDefinitionAdapter"]
