"""Configurations : présentation et devis

Revision ID: q8b5d2f7c4e6
Revises: p7a4c1e6b3d5
Create Date: 2026-11-30 20:00:00.000000

Une configuration (lot D1 du chantier marques et devis) est une liste
d'articles du catalogue avec leurs quantités, présentée à
`/configuration/<slug>` et menant à un devis : `packs` et `pack_items`.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "q8b5d2f7c4e6"
down_revision = "p7a4c1e6b3d5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "packs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("summary", sa.String(length=300), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("media_id", sa.Uuid(), nullable=True),
        sa.Column("brand_id", sa.Uuid(), nullable=True),
        sa.Column("is_published", sa.Boolean(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "translations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("modify_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["media_id"], ["media_assets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["brand_id"], ["brands.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_packs_slug"), "packs", ["slug"], unique=True)
    op.create_index(op.f("ix_packs_brand_id"), "packs", ["brand_id"])
    op.create_index(op.f("ix_packs_is_published"), "packs", ["is_published"])
    op.create_table(
        "pack_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("pack_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("is_optional", sa.Boolean(), nullable=False),
        sa.Column("note", sa.String(length=160), nullable=True),
        sa.Column(
            "translations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["pack_id"], ["packs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_pack_items_pack_id"), "pack_items", ["pack_id"])
    op.create_index(op.f("ix_pack_items_product_id"), "pack_items", ["product_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_pack_items_product_id"), table_name="pack_items")
    op.drop_index(op.f("ix_pack_items_pack_id"), table_name="pack_items")
    op.drop_table("pack_items")
    op.drop_index(op.f("ix_packs_is_published"), table_name="packs")
    op.drop_index(op.f("ix_packs_brand_id"), table_name="packs")
    op.drop_index(op.f("ix_packs_slug"), table_name="packs")
    op.drop_table("packs")
