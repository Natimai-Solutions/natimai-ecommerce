"""retours : date de livraison, type de client, article retournable

Fondations du chantier « Retours et rétractation » :

* ``orders.delivered_at`` : date du passage à « Delivered », point de départ du
  délai de rétractation. Reprise : les commandes déjà livrées prennent leur
  date de dernière modification (à défaut, de création) ;
* ``orders.customer_kind`` (``consumer`` / ``professional``) : figé au
  checkout, la rétractation étant réservée aux particuliers. Reprise :
  professionnel si la commande porte un numéro TAHITI de facturation ou si le
  client appartient à un groupe tarifaire soumis à validation ;
* ``products.returnable`` : case « non retournable » de la fiche produit
  (vraie par défaut).

Revision ID: b4d2f8a6c1e3
Revises: a7c3e9f1b5d8
Create Date: 2026-12-09 10:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = "b4d2f8a6c1e3"
down_revision = "a7c3e9f1b5d8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "orders", sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "orders",
        sa.Column(
            "customer_kind",
            sa.String(length=20),
            nullable=False,
            server_default="consumer",
        ),
    )
    op.add_column(
        "products",
        sa.Column("returnable", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.execute(
        """
        UPDATE orders o
        SET delivered_at = COALESCE(o.modify_at, o.created_at)
        FROM order_statuses s
        WHERE s.id = o.order_status_id AND s.name = 'Delivered'
        """
    )
    op.execute(
        """
        UPDATE orders o
        SET customer_kind = 'professional'
        WHERE COALESCE(TRIM(o.billing_tax_id), '') <> ''
           OR EXISTS (
                SELECT 1 FROM users u JOIN price_groups g ON g.id = u.price_group_id
                WHERE u.id = o.user_id AND g.requires_validation
           )
        """
    )


def downgrade() -> None:
    op.drop_column("products", "returnable")
    op.drop_column("orders", "customer_kind")
    op.drop_column("orders", "delivered_at")
