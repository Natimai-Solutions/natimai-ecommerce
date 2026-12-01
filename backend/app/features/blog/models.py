"""Blog articles (« Conseils », chantier blog §2).

An article is written in the back-office by a « Rédacteur » or a
« Responsable éditorial », reviewed, then published at ``/conseils/<slug>``.
It may cite catalogue products (12 at most, each with a short label) and
configurations; it never carries a price (the storefront cards show the
price of the day and of the customer).

Visibility: ``status == "published"`` **and** ``published_at`` reached; a
future date is a scheduled publication, with no task to run.
"""

# mypy: disable-error-code="assignment,misc"

from __future__ import annotations

import datetime
import uuid
from enum import StrEnum
from typing import Any

from sqlalchemy import Column, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.features.base.models import Base

SLUG_MAX_LENGTH = 80
#: Products an article cites, at most (decision of 01/12/2026).
MAX_PRODUCTS = 12
#: Configurations an article cites, at most.
MAX_PACKS = 12


class BlogPostKind(StrEnum):
    """The sections of the blog (closed list, no tags)."""

    GUIDE = "guide"
    COMPARATIF = "comparatif"
    ACTUALITE = "actualite"
    CAS_CLIENT = "cas_client"


class BlogPostStatus(StrEnum):
    """Editorial state. « Scheduled » is ``published`` with a future date."""

    DRAFT = "draft"
    IN_REVIEW = "in_review"
    PUBLISHED = "published"


class BlogPost(Base, table=True):
    """An article of the blog « Conseils »."""

    __tablename__ = "blog_posts"
    __table_args__ = (Index("ix_blog_posts_publication", "status", "published_at"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    slug: str = Field(max_length=SLUG_MAX_LENGTH, unique=True, index=True)
    kind: str = Field(max_length=20, index=True)
    title: str = Field(max_length=200)
    #: One or two sentences (cards, meta description by default).
    excerpt: str = Field(default="", max_length=300)
    #: HTML from the admin editor, cleaned by nh3 on save.
    body_html: str = Field(default="", sa_column=Column(Text, nullable=False))
    seo_title: str | None = Field(default=None, max_length=70)
    seo_description: str | None = Field(default=None, max_length=160)
    #: No cascade: deleting an image an article uses is refused
    #: (``media_usages``), never silently emptied.
    cover_media_id: uuid.UUID | None = Field(
        default=None, foreign_key="media_assets.id"
    )
    status: str = Field(default=BlogPostStatus.DRAFT.value, max_length=20)
    #: Visible once reached (a future date schedules the publication).
    published_at: datetime.datetime | None = Field(default=None)
    #: Who wrote it and who published it (internal follow-up only: the
    #: storefront signs « L'équipe <boutique> »).
    author_id: uuid.UUID | None = Field(
        default=None, foreign_key="users.id", ondelete="SET NULL", index=True
    )
    reviewed_by_id: uuid.UUID | None = Field(
        default=None, foreign_key="users.id", ondelete="SET NULL"
    )
    brand_id: uuid.UUID | None = Field(
        default=None, foreign_key="brands.id", ondelete="SET NULL", index=True
    )
    category_id: uuid.UUID | None = Field(
        default=None, foreign_key="categories.id", ondelete="SET NULL", index=True
    )
    #: The quote block at the end of the article (lot 2).
    quote_cta: bool = Field(default=True, sa_column_kwargs={"server_default": "true"})
    #: When to read the article again (a guide: one year after publication).
    review_after: datetime.date | None = Field(default=None)
    #: The editor's comment when the article went back to its author.
    review_comment: str | None = Field(default=None, max_length=1000)
    #: ``title``, ``excerpt``, ``body_html``, ``seo_title``,
    #: ``seo_description`` in the other offered languages (optional).
    translations: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class BlogPostProduct(SQLModel, table=True):
    """A product an article cites, in its place, with a short label
    (« Pour 10 postes »)."""

    __tablename__ = "blog_post_products"
    __table_args__ = (
        UniqueConstraint("post_id", "product_id", name="uq_blog_post_products_pair"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    post_id: uuid.UUID = Field(
        foreign_key="blog_posts.id", index=True, ondelete="CASCADE"
    )
    product_id: uuid.UUID = Field(
        foreign_key="products.id", index=True, ondelete="CASCADE"
    )
    position: int = Field(default=0)
    label: str | None = Field(default=None, max_length=80)
    #: ``label`` in the other offered languages.
    translations: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class BlogPostViewDaily(SQLModel, table=True):
    """Views of one article on one day (blog lot 3), like
    ``product_view_daily``: no visitor identity, no raw log; counted from the
    browser only (a bot rendering the page on the server counts nothing)."""

    __tablename__ = "blog_post_view_daily"
    __table_args__ = (
        UniqueConstraint("post_id", "day", name="uq_blog_post_view_daily_day"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    post_id: uuid.UUID = Field(
        foreign_key="blog_posts.id", index=True, ondelete="CASCADE"
    )
    day: datetime.date = Field(index=True)
    views: int = Field(default=0, ge=0)


class BlogPostPack(SQLModel, table=True):
    """A configuration an article cites, in its place."""

    __tablename__ = "blog_post_packs"
    __table_args__ = (
        UniqueConstraint("post_id", "pack_id", name="uq_blog_post_packs_pair"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    post_id: uuid.UUID = Field(
        foreign_key="blog_posts.id", index=True, ondelete="CASCADE"
    )
    pack_id: uuid.UUID = Field(foreign_key="packs.id", index=True, ondelete="CASCADE")
    position: int = Field(default=0)


__all__ = [
    "MAX_PACKS",
    "MAX_PRODUCTS",
    "SLUG_MAX_LENGTH",
    "BlogPost",
    "BlogPostKind",
    "BlogPostPack",
    "BlogPostProduct",
    "BlogPostStatus",
    "BlogPostViewDaily",
]
