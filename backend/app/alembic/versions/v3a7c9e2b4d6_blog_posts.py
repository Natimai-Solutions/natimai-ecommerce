"""Blog « Conseils » : articles, produits et configurations cités

Revision ID: v3a7c9e2b4d6
Revises: u2f9b6d1a8c0
Create Date: 2026-12-01 09:00:00.000000

Lot 1 du chantier blog : `blog_posts` (rubrique, état brouillon / à relire /
publié, date de publication qui vaut programmation quand elle est future,
auteur et relecteur, couverture de la médiathèque sans cascade, traductions),
`blog_post_products` (12 au plus, étiquette traduite) et `blog_post_packs`.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "v3a7c9e2b4d6"
down_revision = "u2f9b6d1a8c0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "blog_posts",
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_admin_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("modify_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("modify_by_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("excerpt", sa.String(length=300), nullable=False),
        sa.Column("body_html", sa.Text(), nullable=False),
        sa.Column("seo_title", sa.String(length=70), nullable=True),
        sa.Column("seo_description", sa.String(length=160), nullable=True),
        sa.Column("cover_media_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("reviewed_by_id", sa.Uuid(), nullable=True),
        sa.Column("brand_id", sa.Uuid(), nullable=True),
        sa.Column("category_id", sa.Uuid(), nullable=True),
        sa.Column(
            "quote_cta", sa.Boolean(), server_default="true", nullable=False
        ),
        sa.Column("review_after", sa.Date(), nullable=True),
        sa.Column("review_comment", sa.String(length=1000), nullable=True),
        sa.Column(
            "translations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["modify_by_id"], ["users.id"]),
        # No ON DELETE: an image an article uses cannot be deleted.
        sa.ForeignKeyConstraint(["cover_media_id"], ["media_assets.id"]),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["reviewed_by_id"], ["users.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["brand_id"], ["brands.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["category_id"], ["categories.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_blog_posts_slug"), "blog_posts", ["slug"], unique=True)
    op.create_index(op.f("ix_blog_posts_kind"), "blog_posts", ["kind"])
    op.create_index(op.f("ix_blog_posts_author_id"), "blog_posts", ["author_id"])
    op.create_index(op.f("ix_blog_posts_brand_id"), "blog_posts", ["brand_id"])
    op.create_index(op.f("ix_blog_posts_category_id"), "blog_posts", ["category_id"])
    op.create_index(
        "ix_blog_posts_publication", "blog_posts", ["status", "published_at"]
    )
    op.create_table(
        "blog_post_products",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("post_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=80), nullable=True),
        sa.Column(
            "translations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["post_id"], ["blog_posts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "post_id", "product_id", name="uq_blog_post_products_pair"
        ),
    )
    op.create_index(
        op.f("ix_blog_post_products_post_id"), "blog_post_products", ["post_id"]
    )
    op.create_index(
        op.f("ix_blog_post_products_product_id"), "blog_post_products", ["product_id"]
    )
    op.create_table(
        "blog_post_packs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("post_id", sa.Uuid(), nullable=False),
        sa.Column("pack_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["post_id"], ["blog_posts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["pack_id"], ["packs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("post_id", "pack_id", name="uq_blog_post_packs_pair"),
    )
    op.create_index(op.f("ix_blog_post_packs_post_id"), "blog_post_packs", ["post_id"])
    op.create_index(op.f("ix_blog_post_packs_pack_id"), "blog_post_packs", ["pack_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_blog_post_packs_pack_id"), table_name="blog_post_packs")
    op.drop_index(op.f("ix_blog_post_packs_post_id"), table_name="blog_post_packs")
    op.drop_table("blog_post_packs")
    op.drop_index(
        op.f("ix_blog_post_products_product_id"), table_name="blog_post_products"
    )
    op.drop_index(
        op.f("ix_blog_post_products_post_id"), table_name="blog_post_products"
    )
    op.drop_table("blog_post_products")
    op.drop_index("ix_blog_posts_publication", table_name="blog_posts")
    op.drop_index(op.f("ix_blog_posts_category_id"), table_name="blog_posts")
    op.drop_index(op.f("ix_blog_posts_brand_id"), table_name="blog_posts")
    op.drop_index(op.f("ix_blog_posts_author_id"), table_name="blog_posts")
    op.drop_index(op.f("ix_blog_posts_kind"), table_name="blog_posts")
    op.drop_index(op.f("ix_blog_posts_slug"), table_name="blog_posts")
    op.drop_table("blog_posts")
