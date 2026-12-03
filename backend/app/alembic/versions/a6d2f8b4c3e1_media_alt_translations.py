"""rédaction IA (lot 6, étape 3) : texte alternatif des images par langue

One nullable JSONB column on ``media_assets``: ``translations``
(``{"en": {"alt": "…", "_source": "<digest>"}}``, ``core/content_i18n``).
The French alternative text stays in ``alt``; the English storefront falls
back on it while no translation exists.

Revision ID: a6d2f8b4c3e1
Revises: f3c5a7e9b2d4
Create Date: 2026-12-02 22:00:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a6d2f8b4c3e1"
down_revision = "f3c5a7e9b2d4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "media_assets",
        sa.Column(
            "translations", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
    )


def downgrade() -> None:
    op.drop_column("media_assets", "translations")
