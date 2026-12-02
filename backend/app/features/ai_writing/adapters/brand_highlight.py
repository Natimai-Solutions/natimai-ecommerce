"""« Notre sélection » lines (lot 2): who the product is for, and why."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import BRAND_HIGHLIGHT_FIELDS, translated_values
from app.features.ai_writing import prompts
from app.features.ai_writing.facts import FactSheet, highlight_sheet
from app.features.ai_writing.registry import BaseAdapter
from app.features.ai_writing.schemas import HIGHLIGHT_FIELD_SPECS, HighlightCopy
from app.features.ai_writing.translate import (
    TranslationSource,
    _brand_name,
    _glossary,
    _merged_entry,
    _texts_of,
    own_texts,
)
from app.features.product.models.brand import BrandHighlight
from app.features.product.models.product import Product
from app.features.product.services.brand_update import (
    highlight_translations,
    update_highlight_texts,
)
from app.features.user.models.user import User


class BrandHighlightAdapter(BaseAdapter):
    entity_type = "brand_highlight"
    task = "brand_highlight"
    fields = HIGHLIGHT_FIELD_SPECS
    translation_fields = BRAND_HIGHLIGHT_FIELDS
    service_claims = True
    not_found_code = "brand.highlight_not_found"
    not_found_message = "This line of the selection no longer exists."
    model = BrandHighlight

    @property
    def output_schema(self) -> type[BaseModel]:
        return HighlightCopy

    async def sheet(
        self, session: AsyncSession, entity: Any, *, human_facts: str | None = None
    ) -> FactSheet:
        # ``LookupError`` when its brand or product went.
        return await highlight_sheet(session, entity, human_facts=human_facts)

    def user_turn(
        self,
        sheet: FactSheet,
        *,
        instructions: str | None = None,
        forced: bool = False,
        fields: Sequence[str] | None = None,
    ) -> str:
        # The draft keeps the fields asked for (``FIELDS_OPTION``); the
        # request is the same whatever they are (lots 1-2, byte for byte).
        del fields
        # A selected product always has its own facts: never thin.
        return prompts.highlight_user_turn(
            sheet.render(),
            human_facts=sheet.render_human(),
            instructions=instructions,
            forced=forced,
        )

    async def save(
        self, session: AsyncSession, entity: Any, kept: dict[str, Any], actor: User
    ) -> None:
        # The line keeps its place and translations.
        await update_highlight_texts(session, entity, kept)

    async def labels(
        self, session: AsyncSession, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, str]:
        rows = (
            await session.exec(
                select(col(BrandHighlight.id), col(Product.name))
                .join(Product, col(Product.id) == col(BrandHighlight.product_id))
                .where(col(BrandHighlight.id).in_(ids))
            )
        ).all()
        return dict(rows)

    async def load_source(
        self, session: AsyncSession, entity: Any, lang: str
    ) -> TranslationSource:
        product = await session.get(Product, entity.product_id)
        if product is None:
            raise LookupError("highlight product gone")
        texts = _texts_of(entity, BRAND_HIGHLIGHT_FIELDS)
        return TranslationSource(
            entity_type=self.entity_type,
            entity=entity,
            lang=lang,
            texts=texts,
            glossary=_glossary(
                await _brand_name(session, entity.brand_id),
                product.manufacturer,
                product.vendor_part_number,
                texts=texts,
            ),
            current=translated_values(
                entity.translations, BRAND_HIGHLIGHT_FIELDS, lang
            ),
            label=product.name,
        )

    async def write_translation(
        self,
        session: AsyncSession,
        source: TranslationSource,
        kept: dict[str, Any],
        actor: User,
    ) -> None:
        entity = source.entity
        own, complete = own_texts(source, kept)
        entity.translations = highlight_translations(
            _merged_entry(entity.translations, source.lang, own, complete=complete),
            previous=entity.translations,
            label=entity.label,
            pitch=entity.pitch,
        )
        session.add(entity)
        await session.commit()


__all__ = ["BrandHighlightAdapter"]
