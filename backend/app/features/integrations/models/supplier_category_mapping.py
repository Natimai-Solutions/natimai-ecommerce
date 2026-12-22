"""Mapping of a supplier's categories to those of the shop (R4 / S5).

Without a mapping, each supplier **subcategory** becomes a shop category
of the same name (``get_or_create_by_name``), then the admin merges or
renames afterwards. A mapping says, for a (category, subcategory) pair
of a supplier:

* where to file its items (``category_id``, or empty = a category named
  after the source, created if needed);
* what is done with them (``action``): ``import`` (normal), ``draft`` (new
  items as drafts), ``deactivate`` (imported but off the storefront) or
  ``skip`` (neither created nor updated).

A mapping on the category alone (empty subcategory) holds for all its
subcategories without a mapping of their own. What is not mapped follows
``Supplier.unmapped_category_action``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import Enum, StrEnum

from pydantic import BaseModel
from pydantic import Field as PydanticField
from sqlalchemy import Column, UniqueConstraint
from sqlalchemy import Enum as SAEnum
from sqlmodel import Field, SQLModel


class CategoryMappingAction(StrEnum):
    """Fate of the items of a supplier (category, subcategory) pair."""

    IMPORT = "import"
    DRAFT = "draft"
    DEACTIVATE = "deactivate"
    SKIP = "skip"


class UnmappedCategoryAction(StrEnum):
    """Fate of the items of a supplier category without a mapping."""

    #: Comportement historique : catégorie au nom de la sous-catégorie.
    AUTO = "auto"
    DRAFT = "draft"
    DEACTIVATE = "deactivate"
    SKIP = "skip"


def _enum_column(enum: type[Enum], default: str) -> Column:  # type: ignore[type-arg]
    return Column(
        SAEnum(
            enum,
            values_callable=lambda e: [m.value for m in e],
            native_enum=False,
            length=20,
        ),
        nullable=False,
        server_default=default,
    )


def normalize_part(value: str | None) -> str:
    """Case and spaces ignored: “Laptops  ” and “laptops” are equivalent."""
    return " ".join((value or "").split()).casefold()


def source_key(category: str | None, subcategory: str | None) -> str:
    """Unique key of a pair, per supplier: ``category|subcategory``."""
    return f"{normalize_part(category)}|{normalize_part(subcategory)}"


class SupplierCategoryMapping(SQLModel, table=True):
    """A mapping rule of a supplier."""

    __tablename__ = "supplier_category_mappings"
    __table_args__ = (
        UniqueConstraint(
            "supplier_id", "source_key", name="uq_supplier_category_mapping_key"
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    supplier_id: uuid.UUID = Field(
        foreign_key="suppliers.id", index=True, ondelete="CASCADE"
    )
    source_category: str | None = Field(default=None, max_length=255)
    source_subcategory: str | None = Field(default=None, max_length=255)
    source_key: str = Field(max_length=520)
    category_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="categories.id",
        index=True,
        description="Shop category; empty = named after the source (created if needed)",
    )
    action: CategoryMappingAction = Field(
        default=CategoryMappingAction.IMPORT,
        sa_column=_enum_column(CategoryMappingAction, "import"),
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class CategoryMappingWrite(BaseModel):
    """A rule sent by the admin (created or replaced according to its key)."""

    source_category: str | None = PydanticField(default=None, max_length=255)
    source_subcategory: str | None = PydanticField(default=None, max_length=255)
    category_id: uuid.UUID | None = None
    action: CategoryMappingAction = CategoryMappingAction.IMPORT


class CategoryMappingPublic(BaseModel):
    id: uuid.UUID
    source_category: str | None
    source_subcategory: str | None
    category_id: uuid.UUID | None
    category_name: str | None = None
    action: CategoryMappingAction
    updated_at: datetime


class ObservedCategory(BaseModel):
    """A (category, subcategory) pair seen at a supplier."""

    source_category: str | None
    source_subcategory: str | None
    #: Articles du fournisseur (en base) ou lignes du fichier portant ce couple.
    count: int
    mapping: CategoryMappingPublic | None = None
    #: Catégorie boutique que l'import retiendrait aujourd'hui (nom), ou None.
    resolved_category_name: str | None = None
    #: Ce que l'import ferait : import | draft | deactivate | skip | filtered.
    effect: str = "import"


__all__ = [
    "CategoryMappingAction",
    "CategoryMappingPublic",
    "CategoryMappingWrite",
    "ObservedCategory",
    "SupplierCategoryMapping",
    "UnmappedCategoryAction",
    "normalize_part",
    "source_key",
]
