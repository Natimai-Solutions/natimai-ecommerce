"""déclinaisons optionnelles par défaut pour les nouveaux produits

Only the column default changes: the products already in the base keep their
value (a parent created before stays « a variant must be chosen »).

Revision ID: b3d7f1a9c5e2
Revises: x5c9e1a4d6f8
Create Date: 2026-12-01 10:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = "b3d7f1a9c5e2"
down_revision = "x5c9e1a4d6f8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "products",
        "variants_optional",
        existing_type=sa.Boolean(),
        existing_nullable=False,
        server_default=sa.text("true"),
    )


def downgrade() -> None:
    op.alter_column(
        "products",
        "variants_optional",
        existing_type=sa.Boolean(),
        existing_nullable=False,
        server_default=sa.text("false"),
    )
