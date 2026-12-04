# mypy: disable-error-code="assignment,misc,override"

import uuid
from typing import Any

from sqlalchemy import Column, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.features.base.models import Base, BaseCreate, BasePublic, BaseUpdate


class BrandBase(Base):
    """Represents brand base."""

    name: str = Field(
        description="Name of the brand",
        max_length=100,
        index=True,
    )
    description: str | None = Field(
        default=None,
        max_length=500,
        description="Description of the brand",
    )
    image_url: str | None = Field(
        default=None,
        max_length=500,
        description="URL of the brand image",
    )
    #: Path of the brand page (``/marque/<slug>``), unique (lot BR).
    slug: str | None = Field(default=None, max_length=120, unique=True, index=True)
    #: Logo from the media library (WebP widths, srcset).
    media_id: uuid.UUID | None = Field(
        default=None, foreign_key="media_assets.id", ondelete="SET NULL"
    )
    #: Created from a supplier's manufacturer name: shown (facet, brand page)
    #: once the admin has checked it.
    is_validated: bool = Field(
        default=True, sa_column_kwargs={"server_default": "true"}
    )
    #: Banner of the brand page, from the media library (lot A of the brand
    #: and quote chantier).
    hero_media_id: uuid.UUID | None = Field(
        default=None, foreign_key="media_assets.id", ondelete="SET NULL"
    )


class BrandCreate(BrandBase, BaseCreate):
    """Represents brand create."""

    pass


class BrandUpdate(BrandBase, BaseUpdate):
    """Represents brand update."""

    name: str | None = None
    description: str | None = None
    image_url: str | None = None
    slug: str | None = None
    media_id: uuid.UUID | None = None
    is_validated: bool | None = None


class Brand(BrandBase, table=True):
    """Represents brand."""

    __tablename__ = "brands"
    id: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
        description="Unique identifier for the brand",
    )
    #: The brand page's long text (HTML from the admin editor, cleaned when
    #: shown): why this brand, warranty, after-sales (lot A). ``description``
    #: stays the summary (page head, meta description).
    long_description: str | None = Field(
        default=None, sa_column=Column(Text, nullable=True)
    )
    #: Title and text of the brand page's quote block, both optional: empty,
    #: the storefront shows its generic text (decision of 01/12/2026).
    quote_title: str | None = Field(default=None, max_length=120)
    quote_text: str | None = Field(default=None, max_length=300)
    #: The brand's official website (``https://www.qnap.com``): the only site
    #: the AI drafting of the brand page may read (admin only, never shown).
    website_url: str | None = Field(default=None, max_length=300)
    #: The description in the other offered languages (R9 / T3).
    translations: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class BrandAlias(SQLModel, table=True):
    """Another spelling of a brand (« HP Inc. », « Hewlett-Packard » → HP),
    stored by its normalized key."""

    __tablename__ = "brand_aliases"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    brand_id: uuid.UUID = Field(foreign_key="brands.id", index=True, ondelete="CASCADE")
    alias: str = Field(max_length=100)
    key: str = Field(max_length=100, unique=True, index=True)


class BrandHighlight(SQLModel, table=True):
    """A model the brand page recommends (« Notre sélection », lot A): the
    product, its place, who it is for (« TPE, 5 postes ») and a pitch."""

    __tablename__ = "brand_highlights"
    __table_args__ = (
        UniqueConstraint("brand_id", "product_id", name="uq_brand_highlights_pair"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    brand_id: uuid.UUID = Field(foreign_key="brands.id", index=True, ondelete="CASCADE")
    product_id: uuid.UUID = Field(
        foreign_key="products.id", index=True, ondelete="CASCADE"
    )
    position: int = Field(default=0)
    label: str | None = Field(default=None, max_length=60)
    pitch: str | None = Field(default=None, max_length=240)
    #: ``label`` and ``pitch`` in the other offered languages.
    translations: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class BrandPublic(BrandBase, BasePublic):
    """Represents brand public."""

    id: uuid.UUID


class BrandsPublic(SQLModel):
    """Represents brands public."""

    data: list[BrandPublic] = Field(
        default_factory=list,
        description="List of brands",
    )
    count: int = Field(
        default=0,
        description="Total number of brands",
    )
