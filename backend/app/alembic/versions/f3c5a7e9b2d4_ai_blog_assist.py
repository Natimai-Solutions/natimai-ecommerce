"""rédaction IA (lot 5) : aide au blog « Conseils »

Two nullable JSONB columns on ``ai_generations``: ``options`` (what a blog
assist was asked: mode, brief, audience, the form's texts) and ``result``
(the answer handed back to the form; the article itself is never written).

Revision ID: f3c5a7e9b2d4
Revises: e7b3c9d1f5a2
Create Date: 2026-12-02 20:00:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "f3c5a7e9b2d4"
down_revision = "e7b3c9d1f5a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ai_generations",
        sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "ai_generations",
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("ai_generations", "result")
    op.drop_column("ai_generations", "options")
