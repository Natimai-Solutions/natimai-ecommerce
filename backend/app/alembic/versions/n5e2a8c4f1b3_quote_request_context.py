"""Devis : demande depuis une page (marque, produit, configuration)

Revision ID: n5e2a8c4f1b3
Revises: d4e5f6a7b8c0
Create Date: 2026-11-30 10:00:00.000000

Une demande de devis ne part plus seulement du panier (lot B du chantier
marques et devis) : `context_type` dit d'où (panier, marque, produit,
configuration) et `context_id` de quoi. Les demandes existantes viennent du
panier. Le besoin s'écrit dans `notes`, portée à 2 000 caractères.
"""

import sqlalchemy as sa
from alembic import op

revision = "n5e2a8c4f1b3"
down_revision = "d4e5f6a7b8c0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "quote_requests",
        sa.Column(
            "context_type",
            sa.String(length=16),
            server_default="cart",
            nullable=False,
        ),
    )
    op.add_column("quote_requests", sa.Column("context_id", sa.Uuid(), nullable=True))
    op.create_index(
        op.f("ix_quote_requests_context_id"), "quote_requests", ["context_id"]
    )
    op.alter_column(
        "quote_requests",
        "notes",
        existing_type=sa.String(length=1000),
        type_=sa.String(length=2000),
        existing_nullable=True,
    )


def downgrade() -> None:
    # A need longer than the old limit is cut rather than refused.
    op.execute("UPDATE quote_requests SET notes = left(notes, 1000)")
    op.alter_column(
        "quote_requests",
        "notes",
        existing_type=sa.String(length=2000),
        type_=sa.String(length=1000),
        existing_nullable=True,
    )
    op.drop_index(op.f("ix_quote_requests_context_id"), table_name="quote_requests")
    op.drop_column("quote_requests", "context_id")
    op.drop_column("quote_requests", "context_type")
