"""rédaction IA (lot 3) : ai_batches, ai_generations.batch_id → ai_batches

Revision ID: d4b8e2a6c1f3
Revises: c1a9e7f3b5d2
Create Date: 2026-12-02 14:00:00.000000

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d4b8e2a6c1f3"
down_revision = "c1a9e7f3b5d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_batches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("anthropic_batch_id", sa.String(length=128), nullable=True),
        sa.Column("task", sa.String(length=32), nullable=False),
        sa.Column(
            "selection",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("effort", sa.String(length=16), nullable=True),
        sa.Column("items_total", sa.Integer(), nullable=False),
        sa.Column("succeeded_count", sa.Integer(), nullable=False),
        sa.Column("insufficient_count", sa.Integer(), nullable=False),
        sa.Column("refused_count", sa.Integer(), nullable=False),
        sa.Column("failed_count", sa.Integer(), nullable=False),
        sa.Column("expired_count", sa.Integer(), nullable=False),
        sa.Column("canceled_count", sa.Integer(), nullable=False),
        sa.Column(
            "skipped",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("reserved_usd", sa.Numeric(10, 6), nullable=False),
        sa.Column("cost_usd", sa.Numeric(10, 6), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("requested_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stuck_alerted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["requested_by_id"], ["users.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_batches_status", "ai_batches", ["status"])
    op.create_index("ix_ai_batches_created_at", "ai_batches", ["created_at"])
    # Lot 1 rows have no batch: no orphan to clean before the constraint.
    op.create_foreign_key(
        "ai_generations_batch_id_fkey",
        "ai_generations",
        "ai_batches",
        ["batch_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_ai_generations_batch_id"), "ai_generations", ["batch_id"]
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_ai_generations_batch_id"), table_name="ai_generations")
    op.drop_constraint(
        "ai_generations_batch_id_fkey", "ai_generations", type_="foreignkey"
    )
    op.drop_index("ix_ai_batches_created_at", table_name="ai_batches")
    op.drop_index("ix_ai_batches_status", table_name="ai_batches")
    op.drop_table("ai_batches")
