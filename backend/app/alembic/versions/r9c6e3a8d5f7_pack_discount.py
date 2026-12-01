"""Configurations : remise à l'achat complet

Revision ID: r9c6e3a8d5f7
Revises: q8b5d2f7c4e6
Create Date: 2026-11-30 22:00:00.000000

Une configuration s'achète directement (lot D2 du chantier marques et
devis) : `packs.discount_pct` est retiré des composants obligatoires quand le
panier contient la configuration complète.
"""

import sqlalchemy as sa
from alembic import op

revision = "r9c6e3a8d5f7"
down_revision = "q8b5d2f7c4e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "packs",
        sa.Column(
            "discount_pct",
            sa.Numeric(precision=5, scale=2),
            server_default="0",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("packs", "discount_pct")
