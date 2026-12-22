"""DB-backed spec definition — editable counterpart to the original YAML catalog."""

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import computed_field
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import JSON, Column, Field, SQLModel

from app.core.content_i18n import SPEC_DEFINITION_FIELDS, translation_status
from app.features.base.page import Page


class SpecDefinitionBase(SQLModel):
    """Shared fields for SpecDefinition."""

    key: str = Field(
        max_length=50, unique=True, description="Canonical spec key, e.g. memory_gb"
    )
    label_fr: str = Field(max_length=200, description="French display label")
    type: str = Field(max_length=10, description="Value type: numeric | enum")
    unit: str | None = Field(
        default=None, max_length=20, description="Unit for numeric specs"
    )
    category_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, server_default="[]"),
        description=(
            "Shop categories (ids) this spec applies to. Empty, together with "
            "an empty ``categories`` keyword list, means every category."
        ),
    )
    categories: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, server_default="[]"),
        description=(
            "Supplier category keywords (Ingram, Icecat) this spec also applies "
            "to, matched case-insensitively in the product's supplier category"
        ),
    )
    aliases: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, server_default="[]"),
        description="Icecat field name aliases (case-insensitive matching)",
    )
    is_active: bool = Field(default=True, index=True)
    highlight_rank: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Position among the key-spec tiles of the product page (1 = first); "
            "None = not highlighted. The page shows the first four the product has."
        ),
    )
    translations: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description=(
            'Translated label per language (R9 / T3): {"en": {"label_fr": "Memory"}}'
        ),
    )


class SpecDefinitionCreate(SpecDefinitionBase):
    pass


class SpecDefinitionUpdate(SQLModel):
    label_fr: str | None = None
    type: str | None = None
    unit: str | None = None
    category_ids: list[str] | None = None
    categories: list[str] | None = None
    aliases: list[str] | None = None
    is_active: bool | None = None
    highlight_rank: int | None = Field(default=None, ge=1)
    translations: dict[str, dict[str, Any]] | None = None


class SpecDefinition(SpecDefinitionBase, table=True):
    """Persistable spec definition — one row per canonical spec key."""

    __tablename__ = "spec_definitions"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SpecDefinitionPublic(SpecDefinitionBase):
    id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def translation_status(self) -> dict[str, str]:
        """Per offered language: ``ok`` / ``stale`` / ``missing`` (R9 / T3)."""
        return translation_status(
            self.translations,
            {f: getattr(self, f, None) for f in SPEC_DEFINITION_FIELDS},
            SPEC_DEFINITION_FIELDS,
        )


class SpecDefinitionsPublic(Page[SpecDefinitionPublic]):
    """Every spec definition (no pagination)."""
