"""Articles sans fournisseur : prix local par défaut

Revision ID: d4a8c2e6f1b9
Revises: b7e3a9c5d2f4
Create Date: 2026-12-04 10:00:00.000000

Data migration (no schema change on ``products``). A product with no supplier
is the shop's own goods: it is now priced ``domestic`` (cost + margin + tax,
no import freight nor customs) by default. The rows created before that rule
kept the historical default ``import``; they are converted when they match
exactly what the new default covers:

- ``supplier_name IS NULL`` (no supplier);
- ``supplier_place_id IS NULL`` (no origin place: with one, the place decides
  the customs regime, as before);
- ``pricing_mode = 'import'`` (``fixed`` / ``domestic`` are explicit choices);
- not a service (always priced ``fixed``) and not supplier-managed.

Downgrade: the converted ids are remembered in the marker table
``migration_d4a8c2e6f1b9_domestic_products`` (dropped by the downgrade), so the
downgrade puts back ``import`` on exactly those rows — and only on those still
``domestic``: a product the admin has since moved to ``fixed`` keeps it. A
product set to ``domestic`` by hand, before or after this migration, is never
touched.
"""

import sqlalchemy as sa
from alembic import op

revision = "d4a8c2e6f1b9"
down_revision = "b7e3a9c5d2f4"
branch_labels = None
depends_on = None

MARKER = "migration_d4a8c2e6f1b9_domestic_products"


def upgrade() -> None:
    op.create_table(
        MARKER,
        sa.Column("product_id", sa.Uuid(), primary_key=True),
    )
    op.execute(
        sa.text(
            f"""
            INSERT INTO {MARKER} (product_id)
            SELECT id FROM products
            WHERE supplier_name IS NULL
              AND supplier_place_id IS NULL
              AND pricing_mode = 'import'
              AND is_service IS NOT TRUE
              AND is_supplier_managed IS NOT TRUE
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            UPDATE products SET pricing_mode = 'domestic'
            WHERE id IN (SELECT product_id FROM {MARKER})
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            f"""
            UPDATE products SET pricing_mode = 'import'
            WHERE pricing_mode = 'domestic'
              AND id IN (SELECT product_id FROM {MARKER})
            """
        )
    )
    op.drop_table(MARKER)
