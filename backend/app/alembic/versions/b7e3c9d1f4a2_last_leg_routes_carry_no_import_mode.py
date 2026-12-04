"""routes vers le client : plus de mode d'import

A last leg (pickup, delivery) is never an import route. One carrying a
service level was taken for one: the product page priced « rapide » on a
pickup route, with no freight, while the cart billed the plane. Its service
level and default-import flag are cleared; saving one is refused from now on.

Revision ID: b7e3c9d1f4a2
Revises: a6d2f8b4c3e1
Create Date: 2026-12-04 02:00:00.000000

"""

from __future__ import annotations

from alembic import op

revision = "b7e3c9d1f4a2"
down_revision = "a6d2f8b4c3e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE shipping_routes SET service_level = NULL, is_default_import = false "
        "WHERE is_to_customer AND (service_level IS NOT NULL OR is_default_import)"
    )


def downgrade() -> None:
    # The cleared values were wrong: nothing to put back.
    pass
