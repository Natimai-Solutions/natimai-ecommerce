"""Produits : vente directe ou sur devis

Revision ID: p7a4c1e6b3d5
Revises: o6f3b9d5a2c4
Create Date: 2026-11-30 18:00:00.000000

Un article peut se vendre sur devis seulement (lot C du chantier marques et
devis) : `products.sale_mode` (`direct` par défaut, ou `quote`) et, pour un
article sur devis, ce que la vitrine montre du prix :
`products.quote_price_hint` (`from` : « à partir de », par défaut ; `none` :
« sur devis », aucun prix).
"""

import sqlalchemy as sa
from alembic import op

revision = "p7a4c1e6b3d5"
down_revision = "o6f3b9d5a2c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "products",
        sa.Column(
            "sale_mode",
            sa.String(length=16),
            server_default="direct",
            nullable=False,
        ),
    )
    op.add_column(
        "products",
        sa.Column(
            "quote_price_hint",
            sa.String(length=16),
            server_default="from",
            nullable=False,
        ),
    )
    op.create_index(op.f("ix_products_sale_mode"), "products", ["sale_mode"])


def downgrade() -> None:
    op.drop_index(op.f("ix_products_sale_mode"), table_name="products")
    op.drop_column("products", "quote_price_hint")
    op.drop_column("products", "sale_mode")
