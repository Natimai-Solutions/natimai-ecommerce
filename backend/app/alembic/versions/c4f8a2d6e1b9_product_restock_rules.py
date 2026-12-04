"""Réassort du stock local : seuil et objectif par article

Revision ID: c4f8a2d6e1b9
Revises: b7e3a9c5d2f4
Create Date: 2026-12-04 10:00:00.000000

Seuil et objectif de réassort du stock local de chaque article (vide = la
valeur par défaut de la boutique), et la date du dernier récapitulatif qui
l'a signalé (une fois par passage sous le seuil).
"""

import sqlalchemy as sa
from alembic import op

revision = "c4f8a2d6e1b9"
down_revision = "b7e3a9c5d2f4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "products", sa.Column("restock_threshold", sa.Integer(), nullable=True)
    )
    op.add_column("products", sa.Column("restock_target", sa.Integer(), nullable=True))
    op.add_column(
        "products",
        sa.Column("restock_alerted_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("products", "restock_alerted_at")
    op.drop_column("products", "restock_target")
    op.drop_column("products", "restock_threshold")
