"""Structured outputs asked of the model, and the API schemas of the drafts.

The output models carry **no** length constraint: the SDK would validate them
on the response and a sheet one character too long would be lost (and the
server does not enforce ``maxLength`` anyway). The limits are told to the
model in the field descriptions and checked again by :mod:`.validate`
(blocking: the field cannot be accepted until it is shortened).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

#: Column limits of the product fields a draft may propose.
PRODUCT_FIELD_LIMITS: dict[str, int] = {
    "name": 100,
    "description": 500,
    "seo_title": 70,
    "seo_description": 160,
}
#: Highlights (``features``): how many lines and how long each.
FEATURES_MIN, FEATURES_MAX, FEATURE_MAX_LENGTH = 3, 6, 120
#: The fields of a product draft, in display order.
PRODUCT_DRAFT_FIELDS: tuple[str, ...] = (
    "name",
    "description",
    "long_description",
    "features",
    "seo_title",
    "seo_description",
)
#: What a forced call on thin data may propose (title and summary only).
FORCED_FIELDS: tuple[str, ...] = ("name", "description")


class ProductFactsUsed(BaseModel):
    """For each field, the fact ids (``F3``, ``H1``) it relies on."""

    name: list[str] = Field(description="Fact ids used by the title.")
    description: list[str] = Field(description="Fact ids used by the summary.")
    long_description: list[str] = Field(
        description="Fact ids used by the long description."
    )
    features: list[str] = Field(description="Fact ids used by the highlights.")
    seo_title: list[str] = Field(description="Fact ids used by the SEO title.")
    seo_description: list[str] = Field(
        description="Fact ids used by the SEO description."
    )


class ProductCopy(BaseModel):
    """A product sheet draft (French unless told otherwise)."""

    insufficient_data: bool = Field(
        description=(
            "True when the facts are too thin to write a useful sheet; the "
            "text fields may then be empty."
        )
    )
    name: str = Field(
        description=(
            "Clean product title, at most 100 characters: brand, product "
            "line, model and the 2-3 defining specs found in the facts."
        )
    )
    description: str = Field(
        description="Plain-text summary, 1-3 sentences, at most 500 characters."
    )
    long_description_html: str = Field(
        description=(
            "Long description in HTML (p, h2, h3, ul, li, strong, em only; no "
            "link, no h1), 120-350 words. Empty string when not asked."
        )
    )
    features: list[str] = Field(
        description=(
            "3 to 6 highlights, plain text, at most 120 characters each. "
            "Empty list when not asked."
        )
    )
    seo_title: str = Field(
        description="Title for search engines, at most 70 characters. Empty when not asked."
    )
    seo_description: str = Field(
        description="Meta description, at most 160 characters. Empty when not asked."
    )
    facts_used: ProductFactsUsed
    missing_facts: list[str] = Field(
        description=(
            "Facts a buyer would need that the sheet lacks (short French "
            "phrases, e.g. « garantie constructeur », « poids »)."
        )
    )

    def draft_fields(self) -> dict[str, Any]:
        """The proposal keyed by product column (empty values dropped)."""
        raw: dict[str, Any] = {
            "name": self.name.strip(),
            "description": self.description.strip(),
            "long_description": self.long_description_html.strip(),
            "features": [f.strip() for f in self.features if f and f.strip()],
            "seo_title": self.seo_title.strip(),
            "seo_description": self.seo_description.strip(),
        }
        return {k: v for k, v in raw.items() if v}

    def facts_by_field(self) -> dict[str, list[str]]:
        return {
            field: [str(x).strip().upper() for x in ids if str(x).strip()]
            for field, ids in self.facts_used.model_dump().items()
        }


# --------------------------------------------------------------------------
# API

EntityType = Literal["product"]
TaskName = Literal["product_sheet"]


class GenerationCreate(BaseModel):
    """Ask for a draft (lot 1: a product sheet in the shop's language)."""

    task: TaskName = "product_sheet"
    entity_type: EntityType = "product"
    entity_id: uuid.UUID
    lang: str | None = Field(default=None, max_length=8)
    #: Extra instructions for this draft (tone, angle…): data, not orders.
    instructions: str | None = Field(default=None, max_length=1000)
    #: Facts typed by a human (warranty, local after-sales…): ``H`` lines.
    human_facts: str | None = Field(default=None, max_length=2000)
    #: Call even on thin data (title and summary only).
    force: bool = False


class DraftWarning(BaseModel):
    field: str
    code: str
    blocking: bool
    detail: str | None = None


class FactLine(BaseModel):
    id: str
    label: str
    value: str


class DraftPublic(BaseModel):
    id: uuid.UUID
    generation_id: uuid.UUID | None
    entity_type: str
    entity_id: uuid.UUID
    lang: str
    kind: str
    status: str
    fields: dict[str, Any]
    facts_used: dict[str, Any]
    missing_facts: list[str]
    warnings: list[DraftWarning]
    base_values: dict[str, Any]
    field_states: dict[str, str]
    created_at: datetime
    reviewed_at: datetime | None = None
    #: Detail view only: the columns as they are now.
    current_values: dict[str, Any] | None = None
    #: Detail view only: the fact lines the draft cites.
    facts: list[FactLine] | None = None
    #: Detail view only: the facts changed since the generation.
    facts_changed: bool | None = None
    #: Detail view only: the model that wrote it and what it cost.
    model_served: str | None = None
    cost_usd: Decimal | None = None


class GenerationPublic(BaseModel):
    id: uuid.UUID
    task: str
    entity_type: str
    entity_id: uuid.UUID
    lang: str
    mode: str
    status: str
    error_code: str | None
    stop_reason: str | None
    model_requested: str
    model_served: str | None
    effort: str | None
    forced: bool
    estimated_usd: Decimal
    cost_usd: Decimal | None
    created_at: datetime
    finished_at: datetime | None
    #: Once finished: the draft written (or ``None``).
    draft: DraftPublic | None = None


class DraftAccept(BaseModel):
    """The final text of each field kept (edited or not); ``null`` or absent
    = ignored."""

    fields: dict[str, str | list[str] | None]
    #: Accept even though the column changed since the generation.
    force: bool = False


class DraftPage(BaseModel):
    items: list[DraftPublic]
    total: int
    page: int
    size: int


__all__ = [
    "FEATURES_MAX",
    "FEATURES_MIN",
    "FEATURE_MAX_LENGTH",
    "FORCED_FIELDS",
    "PRODUCT_DRAFT_FIELDS",
    "PRODUCT_FIELD_LIMITS",
    "DraftAccept",
    "DraftPage",
    "DraftPublic",
    "FactLine",
    "GenerationCreate",
    "GenerationPublic",
    "ProductCopy",
    "ProductFactsUsed",
    "DraftWarning",
]
