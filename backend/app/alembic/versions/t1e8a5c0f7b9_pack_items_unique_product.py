"""Configurations : un produit au plus une fois par configuration

Revision ID: t1e8a5c0f7b9
Revises: s0d7f4b9e6a8
Create Date: 2026-12-01 14:00:00.000000

Vérification du 01/12/2026 du chantier marques et devis : l'enregistrement
refusait déjà un produit en double (`pack.item_duplicate`), la base l'impose
désormais (`uq_pack_items_pack_product`). Les doublons éventuels sont
d'abord retirés : la ligne gardée est la première dans l'ordre de la
configuration.
"""

from alembic import op

revision = "t1e8a5c0f7b9"
down_revision = "s0d7f4b9e6a8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DELETE FROM pack_items
        WHERE id IN (
            SELECT id FROM (
                SELECT id, row_number() OVER (
                    PARTITION BY pack_id, product_id ORDER BY position, id
                ) AS rank
                FROM pack_items
            ) ranked
            WHERE ranked.rank > 1
        )
        """
    )
    op.create_unique_constraint(
        "uq_pack_items_pack_product", "pack_items", ["pack_id", "product_id"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_pack_items_pack_product", "pack_items", type_="unique")
