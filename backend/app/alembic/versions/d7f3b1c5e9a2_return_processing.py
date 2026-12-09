"""retours : traitement en back-office (lot 3)

* ``return_requests`` : qui a décidé, reçu, clôturé (``decided_by_id``,
  ``received_by_id``, ``closed_by_id``), message joint à l'acceptation, motif
  du refus, note de clôture (envoyés au client) et note interne de l'équipe ;
* ``return_request_lines`` : quantité reçue (``received_quantity``), à côté
  de l'état constaté (``condition``).

Le lieu « SAV / non vendable » est créé à la première réception qui en a
besoin ; le type de référence ``return`` des mouvements de stock est une
simple valeur (colonne texte) : rien à migrer pour lui.

Revision ID: d7f3b1c5e9a2
Revises: c6e2a9d4f1b8
Create Date: 2026-12-09 18:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = "d7f3b1c5e9a2"
down_revision = "c6e2a9d4f1b8"
branch_labels = None
depends_on = None

_ACTORS = ("decided_by_id", "received_by_id", "closed_by_id")
_TEXTS = ("decision_message", "rejection_reason", "closing_note", "staff_note")


def upgrade() -> None:
    for column in _ACTORS:
        op.add_column(
            "return_requests",
            sa.Column(column, sa.Uuid(), nullable=True),
        )
        op.create_foreign_key(
            f"fk_return_requests_{column}_users",
            "return_requests",
            "users",
            [column],
            ["id"],
        )
    for column in _TEXTS:
        op.add_column("return_requests", sa.Column(column, sa.Text(), nullable=True))
    op.add_column(
        "return_request_lines",
        sa.Column("received_quantity", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("return_request_lines", "received_quantity")
    for column in reversed(_TEXTS):
        op.drop_column("return_requests", column)
    for column in reversed(_ACTORS):
        op.drop_constraint(
            f"fk_return_requests_{column}_users", "return_requests", type_="foreignkey"
        )
        op.drop_column("return_requests", column)
