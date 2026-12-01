"""Marques : texte long, bandeau et modèles recommandés

Revision ID: o6f3b9d5a2c4
Revises: n5e2a8c4f1b3
Create Date: 2026-11-30 14:00:00.000000

La page d'une marque présente et conseille (lot A du chantier marques et
devis) : un texte long traduit (`brands.long_description`), une image de
bandeau (`brands.hero_media_id`) et une sélection ordonnée de modèles avec
leur étiquette « pour qui » et une accroche (`brand_highlights`).
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "o6f3b9d5a2c4"
down_revision = "n5e2a8c4f1b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("brands", sa.Column("long_description", sa.Text(), nullable=True))
    op.add_column("brands", sa.Column("hero_media_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "brands_hero_media_id_fkey",
        "brands",
        "media_assets",
        ["hero_media_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_table(
        "brand_highlights",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("brand_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("label", sa.String(length=60), nullable=True),
        sa.Column("pitch", sa.String(length=240), nullable=True),
        sa.Column(
            "translations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["brand_id"], ["brands.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("brand_id", "product_id", name="uq_brand_highlights_pair"),
    )
    op.create_index(
        op.f("ix_brand_highlights_brand_id"), "brand_highlights", ["brand_id"]
    )
    op.create_index(
        op.f("ix_brand_highlights_product_id"), "brand_highlights", ["product_id"]
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_brand_highlights_product_id"), table_name="brand_highlights")
    op.drop_index(op.f("ix_brand_highlights_brand_id"), table_name="brand_highlights")
    op.drop_table("brand_highlights")
    op.drop_constraint("brands_hero_media_id_fkey", "brands", type_="foreignkey")
    op.drop_column("brands", "hero_media_id")
    op.drop_column("brands", "long_description")
