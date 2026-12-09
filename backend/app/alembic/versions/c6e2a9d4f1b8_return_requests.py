"""retours : demandes de retour des clients (lot 2)

* ``return_requests`` : numéro RET-AAAA-NNNNN (séquence dédiée
  ``return_number_seq``, comme les numéros de commande), commande, client,
  motif, commentaire, statut, IBAN chiffré et sa forme masquée, titulaire,
  déclaration de rétractation (texte, version, date), langue, horodatages ;
* ``return_request_lines`` : ligne de commande et quantité (au moins 1),
  état constaté à la réception (lot 3) ;
* ``return_request_photos`` : photos d'un défaut ou d'une erreur de
  livraison (fichiers analysés et réencodés, comme ceux de la messagerie) ;

Revision ID: c6e2a9d4f1b8
Revises: b4d2f8a6c1e3
Create Date: 2026-12-09 14:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = "c6e2a9d4f1b8"
down_revision = "b4d2f8a6c1e3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS return_number_seq START WITH 1")
    op.create_table(
        "return_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("number", sa.String(length=20), nullable=False),
        sa.Column("order_id", sa.Uuid(), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("reason", sa.String(length=20), nullable=False),
        sa.Column("comment", sa.String(length=2000), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("iban_encrypted", sa.Text(), nullable=True),
        sa.Column("iban_masked", sa.String(length=40), nullable=True),
        sa.Column("iban_holder", sa.String(length=140), nullable=True),
        sa.Column("declaration_text", sa.Text(), nullable=True),
        sa.Column("declaration_version", sa.String(length=20), nullable=True),
        sa.Column("declared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locale", sa.String(length=10), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_admin_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("modify_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("modify_by_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
    )
    op.create_index(
        "ix_return_requests_number", "return_requests", ["number"], unique=True
    )
    op.create_index("ix_return_requests_order_id", "return_requests", ["order_id"])
    op.create_index("ix_return_requests_user_id", "return_requests", ["user_id"])
    op.create_index("ix_return_requests_status", "return_requests", ["status"])

    op.create_table(
        "return_request_lines",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "return_request_id",
            sa.Uuid(),
            sa.ForeignKey("return_requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "order_line_id",
            sa.Uuid(),
            sa.ForeignKey("order_lines.id"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("condition", sa.String(length=20), nullable=True),
        sa.UniqueConstraint(
            "return_request_id",
            "order_line_id",
            name="uq_return_request_lines_request_line",
        ),
        sa.CheckConstraint("quantity >= 1", name="ck_return_request_lines_quantity"),
    )
    op.create_index(
        "ix_return_request_lines_return_request_id",
        "return_request_lines",
        ["return_request_id"],
    )
    op.create_index(
        "ix_return_request_lines_order_line_id",
        "return_request_lines",
        ["order_line_id"],
    )

    op.create_table(
        "return_request_photos",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "return_request_id",
            sa.Uuid(),
            sa.ForeignKey("return_requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("mime", sa.String(length=100), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("object_key", sa.String(length=500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_return_request_photos_return_request_id",
        "return_request_photos",
        ["return_request_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_return_request_photos_return_request_id",
        table_name="return_request_photos",
    )
    op.drop_table("return_request_photos")
    op.drop_index(
        "ix_return_request_lines_order_line_id", table_name="return_request_lines"
    )
    op.drop_index(
        "ix_return_request_lines_return_request_id",
        table_name="return_request_lines",
    )
    op.drop_table("return_request_lines")
    op.drop_index("ix_return_requests_status", table_name="return_requests")
    op.drop_index("ix_return_requests_user_id", table_name="return_requests")
    op.drop_index("ix_return_requests_order_id", table_name="return_requests")
    op.drop_index("ix_return_requests_number", table_name="return_requests")
    op.drop_table("return_requests")
    op.execute("DROP SEQUENCE IF EXISTS return_number_seq")
