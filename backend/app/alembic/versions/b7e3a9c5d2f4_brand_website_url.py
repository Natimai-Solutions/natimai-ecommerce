"""Marques : site officiel

Revision ID: b7e3a9c5d2f4
Revises: b7e3c9d1f4a2
Create Date: 2026-12-03 10:00:00.000000

Site officiel d'une marque, facultatif : le seul site que la rédaction IA de
la page marque peut consulter.
"""

import sqlalchemy as sa
from alembic import op

revision = "b7e3a9c5d2f4"
down_revision = "b7e3c9d1f4a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "brands", sa.Column("website_url", sa.String(length=300), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("brands", "website_url")
