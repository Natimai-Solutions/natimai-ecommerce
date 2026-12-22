"""Editable storefront pages (« Comment ça marche », CGV…).

A page is HTML written in the back-office editor and rendered by the
storefront after sanitising. A slug that matches a built-in legal page (``cgv``)
replaces its hard-coded content once published; ``comment-ca-marche`` is
seeded so the pre-order principle is explained from day one.
"""

# mypy: disable-error-code="assignment,misc,override"

import datetime
import uuid
from typing import Any

from pydantic import computed_field
from sqlalchemy import Column, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.core.content_i18n import (
    CONTENT_PAGE_FIELDS,
    HOMEPAGE_BLOCK_FIELDS,
    translation_status,
)
from app.features.base.models import Base, BaseCreate, BasePublic, BaseUpdate

SLUG_MAX_LENGTH = 80


class ContentPageBase(Base):
    """Fields shared by the table and its schemas."""

    slug: str = Field(
        max_length=SLUG_MAX_LENGTH,
        index=True,
        unique=True,
        description="URL key, e.g. comment-ca-marche",
    )
    title: str = Field(max_length=200)
    body_html: str = Field(
        default="", sa_type=Text, description="HTML from the admin editor"
    )
    is_published: bool = Field(default=False, index=True)
    translations: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description=(
            "Translated title / body_html per language (R9 / T3): "
            '{"en": {"title": "…", "body_html": "…", "_source": "<digest>"}}'
        ),
    )


class ContentPage(ContentPageBase, table=True):
    """Represents a content page."""

    __tablename__ = "content_pages"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)


class ContentPageCreate(ContentPageBase, BaseCreate):
    """Represents content page create."""

    pass


class ContentPageUpdate(BaseUpdate):
    """Represents content page update."""

    title: str | None = None
    body_html: str | None = None
    is_published: bool | None = None
    translations: dict[str, dict[str, Any]] | None = None


class ContentPageWrite(SQLModel):
    """Admin upsert payload (the slug is in the URL)."""

    title: str = Field(max_length=200)
    body_html: str = ""
    is_published: bool = False
    #: Raw mapping from the editor; validated and stamped by the API.
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)


class ContentPagePublic(ContentPageBase, BasePublic):
    """Admin view."""

    id: uuid.UUID

    @computed_field
    @property
    def translation_status(self) -> dict[str, str]:
        """Per offered language: ``ok`` / ``stale`` / ``missing`` (R9 / T3)."""
        return translation_status(
            self.translations,
            {f: getattr(self, f, None) for f in CONTENT_PAGE_FIELDS},
            CONTENT_PAGE_FIELDS,
        )


class ContentPageSummary(SQLModel):
    """Storefront view: what the page shows, nothing more."""

    slug: str
    title: str
    body_html: str
    #: Language of the texts served: the request's when a translation exists,
    #: else the shop's default (the storefront then says so).
    lang: str = "fr"


class ContentPageTemplateSummary(SQLModel):
    """A built-in legal page the admin can start a page from (R9 / T1)."""

    slug: str
    title: str
    #: A page with this slug already exists (the template would replace its text).
    page_exists: bool = False


class ContentPageTemplate(SQLModel):
    """The template text, seller identity substituted, ready for the editor."""

    slug: str
    title: str
    body_html: str


# --------------------------------------------------------------------------
# Homepage blocks (R2): the sections of the storefront homepage, in order —
# the hero and the banners written in the admin, and the sections the shop
# fills itself (category tiles, featured and most viewed products).
# --------------------------------------------------------------------------
#: Sections whose content the shop computes (title and size set in the admin).
HOMEPAGE_BUILTIN_KINDS: tuple[str, ...] = (
    "categories",
    "featured",
    "popular",
    "collection",
    #: The latest articles of the blog « Conseils » (blog lot 3).
    "latest_articles",
)
#: Sections written in the admin whose title is optional (lot A3, R5 to R7;
#: lot A5, the personal sections of a signed-in customer).
HOMEPAGE_TITLE_OPTIONAL_KINDS: tuple[str, ...] = (
    *HOMEPAGE_BUILTIN_KINDS,
    "personal",
    "reassurance",
    "brand_strip",
    "rich_text",
)
#: The announcement shows above the header of every page, not in the
#: homepage sections (lot A3, R4).
HOMEPAGE_BLOCK_KINDS: tuple[str, ...] = (
    "hero",
    "banner",
    "announcement",
    "reassurance",
    "brand_strip",
    "rich_text",
    "personal",
    *HOMEPAGE_BUILTIN_KINDS,
)
#: Who a section is shown to (chantier accueil et messagerie, R8).
HOMEPAGE_AUDIENCE_SCOPES: tuple[str, ...] = ("all", "guest", "customer")


class HomepageBlockBase(Base):
    """Fields shared by the table and its schemas."""

    kind: str = Field(default="banner", max_length=20, index=True)
    #: Empty for a shop section: the storefront shows its default title.
    title: str = Field(default="", max_length=200)
    subtitle: str | None = Field(default=None, max_length=500)
    cta_label: str | None = Field(default=None, max_length=60)
    cta_link: str | None = Field(
        default=None,
        max_length=500,
        description="Storefront path (/catalogue?cat=…) or absolute https URL",
    )
    media_id: uuid.UUID | None = Field(
        default=None, foreign_key="media_assets.id", index=True, ondelete="SET NULL"
    )
    image_url: str | None = Field(
        default=None, max_length=500, description="External image, when no media is set"
    )
    alt: str | None = Field(default=None, max_length=255)
    #: Text of a free content section (``rich_text``), cleaned by the
    #: storefront before display.
    body_html: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    position: int = Field(default=0, index=True)
    is_published: bool = Field(default=False, index=True)
    starts_at: datetime.datetime | None = Field(default=None)
    ends_at: datetime.datetime | None = Field(default=None)
    translations: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description=(
            "Translated title / subtitle / cta_label / alt per language (R9 / T3)"
        ),
    )
    config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description="Settings of the section type (number of items, period…)",
    )
    audience: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description=(
            "Who sees it: scope all | guest | customer, price_group_ids, locales"
        ),
    )


class HomepageBlock(HomepageBlockBase, table=True):
    """Represents a homepage block."""

    __tablename__ = "homepage_blocks"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)


class HomepageBlockItem(SQLModel, table=True):
    """A product or a category listed in a section, in order (a manual
    selection, chosen categories)."""

    __tablename__ = "homepage_block_items"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    block_id: uuid.UUID = Field(
        foreign_key="homepage_blocks.id", index=True, ondelete="CASCADE"
    )
    position: int = Field(default=0)
    product_id: uuid.UUID | None = Field(
        default=None, foreign_key="products.id", ondelete="CASCADE"
    )
    category_id: uuid.UUID | None = Field(
        default=None, foreign_key="categories.id", ondelete="CASCADE"
    )
    brand_id: uuid.UUID | None = Field(
        default=None, foreign_key="brands.id", ondelete="CASCADE"
    )
    #: Label shown instead of the category's own name (optional).
    label: str | None = Field(default=None, max_length=100)
    #: The label in the other offered languages: ``{"en": "…"}``.
    translations: dict[str, str] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    #: An image of its own for a chosen category's tile (R3).
    media_id: uuid.UUID | None = Field(
        default=None, foreign_key="media_assets.id", ondelete="SET NULL"
    )


class HomepageItemWrite(SQLModel):
    product_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    brand_id: uuid.UUID | None = None
    label: str | None = Field(default=None, max_length=100)
    translations: dict[str, str] = Field(default_factory=dict)
    media_id: uuid.UUID | None = None


class HomepageItemPublic(SQLModel):
    product_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    brand_id: uuid.UUID | None = None
    label: str | None = None
    translations: dict[str, str] = Field(default_factory=dict)
    media_id: uuid.UUID | None = None
    #: Back-office: the chosen image's address (preview).
    image_url: str | None = None
    #: Name of the product or the category (back-office list).
    name: str = ""


class HomepageCategoryTile(SQLModel):
    """A chosen category, ready for the storefront tile."""

    id: uuid.UUID
    title: str
    image_url: str | None = None
    image_srcset: str | None = None


class HomepageBrandTile(SQLModel):
    """A brand of a brand strip: its logo, or its name when it has none,
    leads to its page."""

    id: uuid.UUID
    name: str
    slug: str
    logo: str | None = None
    logo_srcset: str | None = None


class HomepageReassurance(SQLModel):
    """One pictogram and its short text, in the visitor's language."""

    icon: str
    text: str
    link: str | None = None


class HomepageCurrentOrder(SQLModel):
    """The signed-in customer's order in progress, for the homepage card
    (lot A5)."""

    id: uuid.UUID
    order_number: str | None = None
    status: str
    created_at: datetime.datetime | None = None
    total_amount: str
    currency: str | None = None


class HomepageBlockWrite(SQLModel):
    """Admin create / replace payload."""

    kind: str = Field(default="banner", max_length=20)
    title: str = Field(default="", max_length=200)
    subtitle: str | None = Field(default=None, max_length=500)
    cta_label: str | None = Field(default=None, max_length=60)
    cta_link: str | None = Field(default=None, max_length=500)
    media_id: uuid.UUID | None = None
    image_url: str | None = Field(default=None, max_length=500)
    alt: str | None = Field(default=None, max_length=255)
    body_html: str | None = Field(default=None, max_length=20000)
    position: int = 0
    is_published: bool = False
    starts_at: datetime.datetime | None = None
    ends_at: datetime.datetime | None = None
    #: Raw mapping from the editor; validated and stamped by the API.
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)
    audience: dict[str, Any] = Field(default_factory=dict)
    #: Products of a manual selection, categories of a manual « categories »
    #: section, in order; replaces the stored list.
    items: list[HomepageItemWrite] = Field(default_factory=list, max_length=48)


class HomepageOrder(SQLModel):
    """Every active block, in the new display order."""

    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class HomepageImage(SQLModel):
    """An image ready for an ``<img>``: source, srcset and intrinsic size."""

    src: str
    srcset: str | None = None
    width: int | None = None
    height: int | None = None
    alt: str = ""


class HomepageBlockPublic(SQLModel):
    """A block as the storefront and the admin see it."""

    id: uuid.UUID
    kind: str
    title: str
    subtitle: str | None = None
    cta_label: str | None = None
    cta_link: str | None = None
    media_id: uuid.UUID | None = None
    image_url: str | None = None
    alt: str | None = None
    body_html: str | None = None
    position: int = 0
    is_published: bool = False
    starts_at: datetime.datetime | None = None
    ends_at: datetime.datetime | None = None
    image: HomepageImage | None = None
    #: Storefront: the brands of a brand strip, the pictograms of a
    #: reassurance band (lot A3).
    brands: list[HomepageBrandTile] | None = None
    reassurance: list[HomepageReassurance] | None = None
    #: Signed-in customer: their order in progress (personal section, A5).
    current_order: HomepageCurrentOrder | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    audience: dict[str, Any] = Field(default_factory=dict)
    #: Back-office: the listed products / categories.
    items: list[HomepageItemPublic] = Field(default_factory=list)
    #: Storefront: the chosen categories of a manual « categories » section.
    categories: list[HomepageCategoryTile] | None = None
    #: Back-office only (the storefront gets the resolved texts).
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @computed_field
    @property
    def translation_status(self) -> dict[str, str]:
        """Per offered language: ``ok`` / ``stale`` / ``missing`` (R9 / T3)."""
        return translation_status(
            self.translations,
            {f: getattr(self, f, None) for f in HOMEPAGE_BLOCK_FIELDS},
            HOMEPAGE_BLOCK_FIELDS,
        )


# --------------------------------------------------------------------------
# Homepage SEO (chantier accueil et messagerie, lot A4 / R11): the title and
# description search engines show for the homepage, translated. One row.
# --------------------------------------------------------------------------
HOMEPAGE_SEO_FIELDS: tuple[str, ...] = ("title", "description")


class HomepageSeo(SQLModel, table=True):
    __tablename__ = "homepage_seo"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    title: str = Field(default="", max_length=70)
    description: str = Field(default="", max_length=170)
    translations: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    modify_at: datetime.datetime | None = Field(default=None)
    modify_by_id: uuid.UUID | None = Field(
        default=None, foreign_key="users.id", nullable=True, ondelete="SET NULL"
    )


class HomepageSeoWrite(SQLModel):
    title: str = Field(default="", max_length=70)
    description: str = Field(default="", max_length=170)
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)


class HomepageSeoPublic(SQLModel):
    #: The stored row (``None`` until first saved): the AI help's entity.
    id: uuid.UUID | None = None
    title: str = ""
    description: str = ""
    #: Back-office only.
    translations: dict[str, dict[str, Any]] = Field(default_factory=dict)
