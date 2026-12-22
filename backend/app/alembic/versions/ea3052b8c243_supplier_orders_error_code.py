"""commandes fournisseurs : code et détails de l'erreur enregistrée

Une commande fournisseur en échec ne gardait que le texte de son erreur,
que l'admin affichait tel quel. Elle garde désormais aussi son code et ses
détails (`error_code`, `error_details`), que l'admin traduit depuis le
catalogue partagé des erreurs d'API ; le texte reste le repli.

Les lignes existantes gardent leur texte, sans code.

Revision ID: ea3052b8c243
Revises: e0ac8914635e
Create Date: 2026-12-16 14:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = "ea3052b8c243"
down_revision = "e0ac8914635e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "supplier_orders",
        sa.Column("error_code", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "supplier_orders", sa.Column("error_details", sa.JSON(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("supplier_orders", "error_details")
    op.drop_column("supplier_orders", "error_code")
