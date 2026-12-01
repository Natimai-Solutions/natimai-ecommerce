"""Marques : titre et texte du bloc devis de la page marque

Revision ID: x5c9e1a4d6f8
Revises: w4b8d0f3c5e7
Create Date: 2026-12-01 12:00:00.000000

Titre et texte propres à une marque pour le bloc « demande de devis » de sa
page, facultatifs (vides : le texte générique de la vitrine) ; leurs
traductions vont dans la colonne ``translations`` existante.
"""

import sqlalchemy as sa
from alembic import op

revision = "x5c9e1a4d6f8"
down_revision = "w4b8d0f3c5e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "brands", sa.Column("quote_title", sa.String(length=120), nullable=True)
    )
    op.add_column(
        "brands", sa.Column("quote_text", sa.String(length=300), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("brands", "quote_text")
    op.drop_column("brands", "quote_title")
