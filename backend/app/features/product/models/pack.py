"""Configurations (« packs », lot D of the brand and quote chantier).

A configuration is a list of catalogue products with their quantities
(« NAS 4 baies + 2 disques + onduleur »), not a product of its own: at the
order it is the components that are reserved, bought from the supplier,
shipped and invoiced. The configuration presents them together, prices them
together (« à partir de »), and leads to a quote (D1) or to the cart (D2).
"""

# mypy: disable-error-code="assignment,misc"

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Column, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.core.datetimes import utcnow


class Pack(SQLModel, table=True):
    """A configuration shown at ``/configuration/<slug>``."""

    __tablename__ = "packs"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str = Field(max_length=120)
    slug: str = Field(max_length=120, unique=True, index=True)
    #: One or two sentences (cards, meta description).
    summary: str | None = Field(default=None, max_length=300)
    #: The long text (HTML from the admin editor, cleaned when shown).
    description: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    media_id: uuid.UUID | None = Field(
        default=None, foreign_key="media_assets.id", ondelete="SET NULL"
    )
    #: Shown on this brand's page too.
    brand_id: uuid.UUID | None = Field(
        default=None, foreign_key="brands.id", ondelete="SET NULL", index=True
    )
    is_published: bool = Field(default=False, index=True)
    position: int = Field(default=0)
    #: D2: taken off the required components when the cart holds the whole
    #: configuration (each required component in its quantity). 0 = none.
    discount_pct: Decimal = Field(
        default=Decimal("0"),
        ge=0,
        le=50,
        max_digits=5,
        decimal_places=2,
        sa_column_kwargs={"server_default": "0"},
    )
    #: ``name``, ``summary``, ``description`` in the other offered languages.
    translations: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    created_at: datetime = Field(default_factory=utcnow)
    modify_at: datetime | None = Field(default=None)


class PackItem(SQLModel, table=True):
    """A component of a configuration, in its quantity (a product at most
    once per configuration)."""

    __tablename__ = "pack_items"
    __table_args__ = (
        UniqueConstraint("pack_id", "product_id", name="uq_pack_items_pack_product"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    pack_id: uuid.UUID = Field(foreign_key="packs.id", index=True, ondelete="CASCADE")
    product_id: uuid.UUID = Field(
        foreign_key="products.id", index=True, ondelete="CASCADE"
    )
    quantity: int = Field(default=1, ge=1, le=999)
    position: int = Field(default=0)
    #: An option the customer may tick (a second disk, an extended warranty):
    #: outside the « à partir de » price and the D2 discount.
    is_optional: bool = Field(default=False)
    #: What it is for (« pour la sauvegarde »), translated.
    note: str | None = Field(default=None, max_length=160)
    translations: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
