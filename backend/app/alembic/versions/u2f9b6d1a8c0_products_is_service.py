"""Articles de service : products.is_service

Revision ID: u2f9b6d1a8c0
Revises: t1e8a5c0f7b9
Create Date: 2026-12-01 18:00:00.000000

Décision du 01/12/2026 (chantier marques et devis, lot D) : une prestation
(installation, paramétrage, mise en service) se vend en ligne comme un
article. Rien n'est expédié : ni stock ni achat fournisseur, ni poids, ni
fret, ni douane, ni départ groupé ; elle peut être composant d'une
configuration et figure sur la facture comme toute ligne.
"""

import sqlalchemy as sa
from alembic import op

revision = "u2f9b6d1a8c0"
down_revision = "t1e8a5c0f7b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "products",
        sa.Column(
            "is_service",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("products", "is_service")
