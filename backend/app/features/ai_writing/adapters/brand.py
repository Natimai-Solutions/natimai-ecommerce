"""Brand sheets (lot 2): summary, the page's long text, the quote block."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import BRAND_FIELDS, translated_values
from app.features.ai_writing import prompts
from app.features.ai_writing.facts import FactSheet, brand_sheet
from app.features.ai_writing.images import (
    EntityImage,
    from_media,
    gather,
    html_images,
)
from app.features.ai_writing.registry import BaseAdapter
from app.features.ai_writing.schemas import BRAND_FIELD_SPECS, BrandCopy
from app.features.ai_writing.translate import (
    TranslationSource,
    _glossary,
    _merged_entry,
    _texts_of,
    own_texts,
)
from app.features.product.models.brand import Brand
from app.features.product.services.brand_update import (
    set_brand_translations,
    update_brand_texts,
)
from app.features.user.models.user import User


class BrandAdapter(BaseAdapter):
    entity_type = "brand"
    task = "brand_sheet"
    fields = BRAND_FIELD_SPECS
    translation_fields = BRAND_FIELDS
    translation_html = ("long_description",)
    #: The catalogue knows nothing of the brand's service.
    service_claims = True
    not_found_code = "brand.not_found"
    not_found_message = "Brand not found."
    model = Brand
    # Lot 6, step 3: a placement plan and the check before publishing.
    modes = ("fill", "advise")
    advice_kinds = ("image_plan", "image_check")
    image_kinds = ("image_plan", "image_check")
    pickable_media_kinds = ("branding", "other")

    def images(self, entity: Any) -> list[EntityImage]:
        """The banner, the logo, then the images of the long text."""
        return gather(
            from_media(entity.hero_media_id, "hero"),
            from_media(entity.media_id, "logo"),
            html_images(entity.long_description),
        )

    @property
    def output_schema(self) -> type[BaseModel]:
        return BrandCopy

    async def sheet(
        self, session: AsyncSession, entity: Any, *, human_facts: str | None = None
    ) -> FactSheet:
        return await brand_sheet(session, entity, human_facts=human_facts)

    def thin_data(self, sheet: FactSheet, min_facts: int) -> bool:
        """Nothing of the brand on sale and no fact typed by a person (the
        catalogue is all the model would know)."""
        del min_facts
        return not sheet.catalogue_size and not sheet.human

    def missing(self, sheet: FactSheet, min_facts: int) -> list[str]:
        return ["no_catalogue"] if self.thin_data(sheet, min_facts) else []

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
        return prompts.brand_user_turn(
            sheet.render(),
            human_facts=sheet.render_human(),
            instructions=instructions,
            forced=forced,
            web_facts=sheet.render_web(),
        )

    def web_url(self, entity: Any) -> str | None:
        """The brand's official website: the research reads it before the
        draft (web_research.py)."""
        return getattr(entity, "website_url", None) or None

    async def save(
        self, session: AsyncSession, entity: Any, kept: dict[str, Any], actor: User
    ) -> None:
        # Field by field: the others and the translations untouched.
        await update_brand_texts(session, entity, kept)

    async def labels(
        self, session: AsyncSession, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, str]:
        rows = (
            await session.exec(
                select(col(Brand.id), col(Brand.name)).where(col(Brand.id).in_(ids))
            )
        ).all()
        return dict(rows)

    async def load_source(
        self, session: AsyncSession, entity: Any, lang: str
    ) -> TranslationSource:
        texts = _texts_of(entity, BRAND_FIELDS)
        return TranslationSource(
            entity_type=self.entity_type,
            entity=entity,
            lang=lang,
            texts=texts,
            glossary=_glossary(entity.name, texts=texts),
            current=translated_values(entity.translations, BRAND_FIELDS, lang),
            label=entity.name,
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
        set_brand_translations(
            entity,
            _merged_entry(entity.translations, source.lang, own, complete=complete),
        )
        session.add(entity)
        await session.commit()


__all__ = ["BrandAdapter"]
