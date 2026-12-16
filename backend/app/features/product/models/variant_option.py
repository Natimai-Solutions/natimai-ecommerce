"""The variant options referential: « Couleur » and its values « Noir »,
« Blanc »…

A variant stores its options as text (``Product.variant_options``,
``{"Couleur": "Noir"}``): the cart, the order and the invoice never read
more. The referential holds what that text alone cannot: the allowed
spellings (one « Couleur », one « Noir »), the display order, the
translations entered once, and a colour swatch. ``name`` / ``value`` are
the canonical texts the variants store; renaming one rewrites them.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import computed_field
from sqlalchemy import Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Column, Field, SQLModel

from app.core.content_i18n import (
    VARIANT_OPTION_FIELDS,
    VARIANT_OPTION_VALUE_FIELDS,
    translation_status,
)
from app.features.base.page import Page

#: « #1A2B3C »: the swatch of a colour value.
SWATCH_PATTERN = r"^#[0-9A-Fa-f]{6}$"


class VariantOption(SQLModel, table=True):
    """An option variants differ by (« Couleur », « Taille », « Capacité »)."""

    __tablename__ = "variant_options"
    __table_args__ = (
        # « Couleur » and « couleur » are the same option.
        Index("ux_variant_options_name_ci", text("lower(name)"), unique=True),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str = Field(
        max_length=60,
        description="Canonical name, as stored in the variants (unique, any case)",
    )
    position: int = Field(default=0, description="Selector order (0 first)")
    is_color: bool = Field(
        default=False, description="Values carry a colour swatch on the storefront"
    )
    translations: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description='Translated name per language: {"en": {"name": "Colour"}}',
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class VariantOptionValue(SQLModel, table=True):
    """An allowed value of an option (« Noir » for « Couleur »)."""

    __tablename__ = "variant_option_values"
    __table_args__ = (
        # « Noir » and « noir » are the same value of an option.
        Index(
            "ux_variant_option_values_value_ci",
            "option_id",
            text("lower(value)"),
            unique=True,
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    option_id: uuid.UUID = Field(
        foreign_key="variant_options.id", index=True, ondelete="CASCADE"
    )
    value: str = Field(
        max_length=60,
        description="Canonical value, as stored in the variants (unique per option)",
    )
    position: int = Field(default=0, description="Order among the option's values")
    swatch: str | None = Field(
        default=None, max_length=7, description="Colour swatch « #RRGGBB »"
    )
    translations: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description='Translated value per language: {"en": {"value": "Black"}}',
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class VariantOptionValuePublic(SQLModel):
    """A value seen from the back office."""

    id: uuid.UUID
    value: str
    position: int
    swatch: str | None = None
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)
    #: Variants (retired ones included) storing this value.
    usage: int = 0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def translation_status(self) -> dict[str, str]:
        """Per offered language: ``ok`` / ``stale`` / ``missing``."""
        return translation_status(
            self.translations, {"value": self.value}, VARIANT_OPTION_VALUE_FIELDS
        )


class VariantOptionPublic(SQLModel):
    """An option and its values, seen from the back office."""

    id: uuid.UUID
    name: str
    position: int
    is_color: bool
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)
    values: list[VariantOptionValuePublic] = Field(default_factory=list)
    #: Variants (retired ones included) storing this option.
    usage: int = 0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def translation_status(self) -> dict[str, str]:
        """Per offered language: ``ok`` / ``stale`` / ``missing``."""
        return translation_status(
            self.translations, {"name": self.name}, VARIANT_OPTION_FIELDS
        )


class VariantOptionsPublic(Page[VariantOptionPublic]):
    """Every variant option with its values (no pagination)."""


# -- storefront ----------------------------------------------------------------


class VariantAxisValue(SQLModel):
    """One value of a product page selector, in the visitor's language."""

    #: The canonical text the variants store (what the selection matches).
    value: str
    label: str
    swatch: str | None = None


class VariantAxis(SQLModel):
    """One selector of a product page (« Couleur »), ordered and translated."""

    #: The canonical option name the variants store.
    key: str
    label: str
    is_color: bool = False
    values: list[VariantAxisValue] = Field(default_factory=list)


__all__ = [
    "SWATCH_PATTERN",
    "VariantAxis",
    "VariantAxisValue",
    "VariantOption",
    "VariantOptionPublic",
    "VariantOptionValue",
    "VariantOptionValuePublic",
    "VariantOptionsPublic",
]
