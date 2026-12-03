"""Product sheets (lot 1): title, summaries, highlights, SEO texts."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.content_i18n import PRODUCT_FIELDS, translated_values
from app.core.html_clean import clean_html_translations
from app.features.ai_writing import prompts
from app.features.ai_writing.facts import FactSheet, load_product_facts
from app.features.ai_writing.images import EntityImage, from_url, gather
from app.features.ai_writing.registry import BaseAdapter
from app.features.ai_writing.schemas import PRODUCT_FIELD_SPECS, ProductCopy
from app.features.ai_writing.translate import (
    TranslationSource,
    _brand_name,
    _glossary,
    _merged_entry,
    _texts_of,
    own_texts,
)
from app.features.product.models.product import Product, ProductUpdate
from app.features.product.services.product_update import (
    apply_product_update,
    clean_features,
    read_product,
)
from app.features.user.models.user import User


class ProductAdapter(BaseAdapter):
    entity_type = "product"
    task = "product_sheet"
    fields = PRODUCT_FIELD_SPECS
    translation_fields = PRODUCT_FIELDS
    translation_html = ("long_description",)
    not_found_code = "product.not_found"
    not_found_message = "Product not found."
    model = Product
    # Lot 6, step 3: what the sheet's images lack (an advice).
    modes = ("fill", "advise")
    advice_kinds = ("sheet_images",)
    image_kinds = ("sheet_images",)

    def images(self, entity: Any) -> list[EntityImage]:
        """The main image, then the gallery (an external URL is counted,
        never sent)."""
        # Counted only (each Icecat picture once).
        icecat = [
            EntityImage(role="icecat", asset_id=None, url=f"icecat:{index}")
            for index, item in enumerate(entity.icecat_images or [])
            if item
        ]
        supplier = (
            [EntityImage(role="supplier", asset_id=None, url=entity.supplier_image_url)]
            if entity.supplier_image_url
            and entity.supplier_image_url != entity.image_url
            else []
        )
        return gather(
            from_url(entity.image_url, "main"),
            [
                image
                for url in entity.gallery_urls or []
                if (image := from_url(str(url), "gallery")) is not None
            ],
            supplier,
            icecat,
        )

    @property
    def output_schema(self) -> type[BaseModel]:
        return ProductCopy

    async def load_for_save(self, session: AsyncSession, entity_id: uuid.UUID) -> Any:
        # The API's own 404 (``details.product_id``), as a manual edit.
        return await read_product(session, entity_id)

    async def sheet(
        self, session: AsyncSession, entity: Any, *, human_facts: str | None = None
    ) -> FactSheet:
        return await load_product_facts(session, entity, human_facts=human_facts)

    def thin_data(self, sheet: FactSheet, min_facts: int) -> bool:
        """No Icecat and fewer content facts (the human's included) than
        ``ai_min_facts``."""
        return (
            not sheet.has_icecat and sheet.content_count + len(sheet.human) < min_facts
        )

    def missing(self, sheet: FactSheet, min_facts: int) -> list[str]:
        if not self.thin_data(sheet, min_facts):
            return []
        return ["no_icecat", "few_facts"]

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
        return prompts.product_user_turn(
            sheet.render(),
            human_facts=sheet.render_human(),
            instructions=instructions,
            forced=forced,
        )

    async def save(
        self, session: AsyncSession, entity: Any, kept: dict[str, Any], actor: User
    ) -> None:
        # The same path as a manual edit: locked against the supplier sync
        # and Icecat, the long description cleaned.
        await apply_product_update(session, entity, ProductUpdate(**kept), actor)

    async def labels(
        self, session: AsyncSession, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, str]:
        rows = (
            await session.exec(
                select(col(Product.id), col(Product.name)).where(
                    col(Product.id).in_(ids)
                )
            )
        ).all()
        return dict(rows)

    async def load_source(
        self, session: AsyncSession, entity: Any, lang: str
    ) -> TranslationSource:
        texts = _texts_of(entity, PRODUCT_FIELDS)
        return TranslationSource(
            entity_type=self.entity_type,
            entity=entity,
            lang=lang,
            texts=texts,
            glossary=_glossary(
                entity.manufacturer,
                await _brand_name(session, getattr(entity, "brand_id", None)),
                entity.vendor_part_number,
                texts=texts,
            ),
            current=translated_values(entity.translations, PRODUCT_FIELDS, lang),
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
        if "features" in own:
            own["features"] = clean_features(own["features"]) or []
        incoming = clean_html_translations(
            _merged_entry(entity.translations, source.lang, own, complete=complete),
            self.translation_html,
        )
        await apply_product_update(
            session, entity, ProductUpdate(translations=incoming), actor
        )


__all__ = ["ProductAdapter"]
