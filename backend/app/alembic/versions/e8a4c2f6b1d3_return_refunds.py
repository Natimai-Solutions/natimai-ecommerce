"""retours : remboursement et avoir par lignes (lot 4)

* ``refunds`` : le retour remboursé (``return_id``), le genre de
  remboursement (``kind`` : ``provider``, ``manual``, ``store_credit`` ;
  ``provider`` pour les lignes existantes) et la clé d'idempotence envoyée au
  prestataire (``idempotency_key``, unique) ;
* ``return_requests`` : les montants figés au remboursement (lignes, décote
  et son motif, frais, port du retour remboursé, montant de l'avoir, montant
  remboursé, devise), qui a demandé le remboursement et quand, qui l'a
  terminé et quand, la date d'effacement de l'IBAN ;
* ``return_request_lines`` : montant remboursé, décote, prix unitaire net et
  taux de taxe facturé de chaque ligne ;
* ``orders`` : ``balance_cancelled_at`` — le solde d'une commande à acompte
  revenue en entier n'est plus demandé.

Le statut ``refund_pending`` est une simple valeur (colonne texte) ; le
retour arrière remet les retours dans ce statut à ``received``.

Revision ID: e8a4c2f6b1d3
Revises: d7f3b1c5e9a2
Create Date: 2026-12-09 20:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = "e8a4c2f6b1d3"
down_revision = "d7f3b1c5e9a2"
branch_labels = None
depends_on = None

_AMOUNT = sa.Numeric(precision=12, scale=2)
_ZERO_AMOUNTS = (
    "deduction_amount",
    "fees_amount",
    "return_shipping_amount",
    "postage_wallet_amount",
)
_NULL_AMOUNTS = ("lines_amount", "credited_amount", "refund_amount")
_ACTORS = ("refund_requested_by_id", "refunded_by_id")
_DATES = ("refund_requested_at", "refunded_at", "iban_erased_at")


def upgrade() -> None:
    op.add_column("refunds", sa.Column("return_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_refunds_return_id_return_requests",
        "refunds",
        "return_requests",
        ["return_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_refunds_return_id", "refunds", ["return_id"])
    op.add_column(
        "refunds",
        sa.Column(
            "kind",
            sa.String(length=20),
            nullable=False,
            server_default="provider",
        ),
    )
    op.add_column(
        "refunds", sa.Column("idempotency_key", sa.String(length=64), nullable=True)
    )
    op.create_index(
        "ix_refunds_idempotency_key", "refunds", ["idempotency_key"], unique=True
    )

    op.add_column(
        "return_requests", sa.Column("currency", sa.String(length=8), nullable=True)
    )
    for column in _NULL_AMOUNTS:
        op.add_column("return_requests", sa.Column(column, _AMOUNT, nullable=True))
    for column in _ZERO_AMOUNTS:
        op.add_column(
            "return_requests",
            sa.Column(column, _AMOUNT, nullable=False, server_default="0"),
        )
    op.add_column(
        "return_requests", sa.Column("deduction_reason", sa.Text(), nullable=True)
    )
    for column in _DATES:
        op.add_column(
            "return_requests",
            sa.Column(column, sa.DateTime(timezone=True), nullable=True),
        )
    for column in _ACTORS:
        op.add_column("return_requests", sa.Column(column, sa.Uuid(), nullable=True))
        op.create_foreign_key(
            f"fk_return_requests_{column}_users",
            "return_requests",
            "users",
            [column],
            ["id"],
        )

    op.add_column(
        "return_request_lines", sa.Column("refund_amount", _AMOUNT, nullable=True)
    )
    op.add_column(
        "return_request_lines",
        sa.Column("deduction_amount", _AMOUNT, nullable=False, server_default="0"),
    )
    op.add_column(
        "return_request_lines",
        sa.Column("unit_price_incl_tax", _AMOUNT, nullable=True),
    )
    op.add_column(
        "return_request_lines",
        sa.Column("tax_rate_pct", sa.Numeric(precision=6, scale=3), nullable=True),
    )

    op.add_column(
        "orders",
        sa.Column("balance_cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    # A return whose refund is under way has refunds that already moved
    # money; set back to « received » and unlinked from them, it would be
    # refunded a second time after an upgrade. Settle them first.
    pending = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT count(*) FROM return_requests WHERE status = 'refund_pending'"
            )
        )
        .scalar()
    )
    if pending:
        raise RuntimeError(
            f"{pending} return(s) have a refund under way (refund_pending): "
            "settle them (refunded) before downgrading this revision."
        )
    op.drop_column("orders", "balance_cancelled_at")

    for column in ("tax_rate_pct", "unit_price_incl_tax", "deduction_amount"):
        op.drop_column("return_request_lines", column)
    op.drop_column("return_request_lines", "refund_amount")

    for column in reversed(_ACTORS):
        op.drop_constraint(
            f"fk_return_requests_{column}_users", "return_requests", type_="foreignkey"
        )
        op.drop_column("return_requests", column)
    for column in reversed(_DATES):
        op.drop_column("return_requests", column)
    op.drop_column("return_requests", "deduction_reason")
    for column in reversed(_ZERO_AMOUNTS):
        op.drop_column("return_requests", column)
    for column in reversed(_NULL_AMOUNTS):
        op.drop_column("return_requests", column)
    op.drop_column("return_requests", "currency")

    op.drop_index("ix_refunds_idempotency_key", table_name="refunds")
    op.drop_column("refunds", "idempotency_key")
    op.drop_column("refunds", "kind")
    op.drop_index("ix_refunds_return_id", table_name="refunds")
    op.drop_constraint(
        "fk_refunds_return_id_return_requests", "refunds", type_="foreignkey"
    )
    op.drop_column("refunds", "return_id")
