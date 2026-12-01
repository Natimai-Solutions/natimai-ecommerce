"""Commandes : part de la remise due aux configurations

Revision ID: s0d7f4b9e6a8
Revises: r9c6e3a8d5f7
Create Date: 2026-12-01 10:00:00.000000

Vérification du 01/12/2026 du chantier marques et devis : la remise d'une
commande sépare la part du code promo de celle des configurations
(`orders.pack_discount_amount`, `discount_amount` reste le total) et nomme
les configurations remisées (`orders.pack_discounts`), pour la facture.
"""

import sqlalchemy as sa
from alembic import op

revision = "s0d7f4b9e6a8"
down_revision = "r9c6e3a8d5f7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "orders",
        sa.Column(
            "pack_discount_amount",
            sa.Numeric(precision=12, scale=2),
            server_default="0",
            nullable=False,
        ),
    )
    op.add_column("orders", sa.Column("pack_discounts", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "pack_discounts")
    op.drop_column("orders", "pack_discount_amount")
