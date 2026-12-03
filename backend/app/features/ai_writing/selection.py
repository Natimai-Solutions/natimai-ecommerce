"""Which products a catalogue batch is about, and the content filters of the
admin product list (the same conditions, so « Proposer en lot » sends what
the list shows).

Content filters (``content=`` on the admin product list, ``filters`` of a
batch selection):

- ``ai_draft``: an AI draft is waiting for review;
- ``no_long_text``: no long description;
- ``raw_title``: the supplier's title as it came (all capitals, synced by a
  supplier, the name never set by hand);
- ``no_icecat``: not enriched by Icecat.

A batch only writes for active, sellable parent products: never an archived
product, a variant (texts are written at the parent's level), a service or a
gift card.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import and_, cast, func, literal, or_, type_coerce
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import col, select

from app.features.ai_writing.models import AiDraft, DraftStatus
from app.features.product.models.product import Product

ContentFilter = Literal["ai_draft", "no_long_text", "raw_title", "no_icecat"]
TranslatableType = Literal["product", "brand", "brand_highlight", "blog_post"]
CONTENT_FILTERS: tuple[str, ...] = (
    "ai_draft",
    "no_long_text",
    "raw_title",
    "no_icecat",
)

#: Hard cap of a hand-picked list (the setting ``ai_batch_max_items`` may be
#: lower).
PRODUCT_IDS_MAX = 300


def locked_condition(field: str) -> Any:
    """SQL: ``field`` is locked by a person (``overridden_fields``)."""
    locks = func.coalesce(
        cast(col(Product.overridden_fields), JSONB), cast(literal("[]"), JSONB)
    )
    return type_coerce(locks, JSONB).contains([field])


def pending_draft_condition() -> Any:
    """SQL: the product has an AI draft waiting for review."""
    return col(Product.id).in_(
        select(col(AiDraft.entity_id)).where(
            col(AiDraft.entity_type) == "product",
            col(AiDraft.status) == DraftStatus.PROPOSED.value,
        )
    )


def content_condition(name: str) -> Any | None:
    """SQL of one content filter (``None`` for an unknown name)."""
    if name == "ai_draft":
        return pending_draft_condition()
    if name == "no_long_text":
        return or_(
            col(Product.long_description).is_(None),
            func.length(func.trim(col(Product.long_description))) == 0,
        )
    if name == "raw_title":
        return and_(
            col(Product.is_supplier_managed).is_(True),
            col(Product.name) == func.upper(col(Product.name)),
            # At least one letter: « 12345 » is not a shouted title.
            col(Product.name) != func.lower(col(Product.name)),
            ~locked_condition("name"),
        )
    if name == "no_icecat":
        return col(Product.is_enriched).is_(False)
    return None


class BatchSelection(BaseModel):
    """What a catalogue batch is about (combined with AND)."""

    category_id: uuid.UUID | None = None
    brand_id: uuid.UUID | None = None
    #: Products picked by hand (the admin product list's selection).
    product_ids: list[uuid.UUID] = Field(
        default_factory=list, max_length=PRODUCT_IDS_MAX
    )
    #: Only products with an Icecat sheet.
    only_enriched: bool = False
    #: Also products whose every target field is locked by a person.
    include_locked: bool = False
    filters: list[ContentFilter] = Field(default_factory=list, max_length=4)
    #: A translation batch (lot 4): the kind of text and the ones picked
    #: (the « Traductions » tab's selection). Ignored by a writing batch.
    entity_type: TranslatableType | None = None
    entity_ids: list[uuid.UUID] = Field(
        default_factory=list, max_length=PRODUCT_IDS_MAX
    )


def selection_conditions(selection: BatchSelection) -> list[Any]:
    """The SQL conditions of ``selection`` on ``products``."""
    from app.features.product.services.category_tree import (
        product_in_category_condition,
    )

    conditions: list[Any] = [
        # Archived products (gone from the supplier) are not worth a call.
        col(Product.is_active).is_(True),
        col(Product.parent_product_id).is_(None),
        col(Product.is_service).is_(False),
        col(Product.gift_card_amount).is_(None),
    ]
    if selection.product_ids:
        conditions.append(col(Product.id).in_(selection.product_ids))
    if selection.category_id is not None:
        conditions.append(product_in_category_condition(selection.category_id))
    if selection.brand_id is not None:
        conditions.append(col(Product.brand_id) == selection.brand_id)
    if selection.only_enriched:
        conditions.append(col(Product.is_enriched).is_(True))
    for name in selection.filters:
        condition = content_condition(name)
        if condition is not None:
            conditions.append(condition)
    return conditions


__all__ = [
    "CONTENT_FILTERS",
    "PRODUCT_IDS_MAX",
    "BatchSelection",
    "ContentFilter",
    "TranslatableType",
    "content_condition",
    "locked_condition",
    "pending_draft_condition",
    "selection_conditions",
]
