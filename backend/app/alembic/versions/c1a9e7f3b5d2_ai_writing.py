"""rédaction IA (lot 1) : ai_generations, ai_drafts, ai_budget_alerts,
products.seo_title / seo_description

Adding ``seo_title`` and ``seo_description`` to the translated fields of a
product changes its source digest (``content_i18n.source_digest``): every
product translation would read « stale ». The upgrade re-stamps ``_source``
of the entries whose stored digest equals the digest of the three former
fields (they were up to date: the new fields are empty, so they still are);
the others stay stale, as before. The digest function is frozen here: the
migration must not follow later changes of the application code.

Revision ID: c1a9e7f3b5d2
Revises: b3d7f1a9c5e2
Create Date: 2026-12-02 10:00:00.000000

"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c1a9e7f3b5d2"
down_revision = "b3d7f1a9c5e2"
branch_labels = None
depends_on = None

OLD_FIELDS = ("name", "description", "long_description")
NEW_FIELDS = (*OLD_FIELDS, "seo_title", "seo_description")


def _digest(values: Mapping[str, Any], fields: Sequence[str]) -> str:
    """Frozen copy of ``content_i18n.source_digest`` (2026-12-02)."""
    joined = "\x1f".join(str(values.get(field) or "").strip() for field in fields)
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:16]  # noqa: S324


def restamp(conn: sa.engine.Connection, *, old: Sequence[str], new: Sequence[str]) -> int:
    """Re-stamp the product translations that were up to date under ``old``
    with the digest of ``new``; returns how many products changed."""
    columns = ", ".join(sorted(set(old) | set(new)))
    rows = conn.execute(
        sa.text(
            f"SELECT id, translations, {columns} FROM products "  # noqa: S608
            "WHERE translations IS NOT NULL AND translations::text <> '{}'"
        )
    ).mappings()
    changed = 0
    for row in rows.all():
        translations = row["translations"]
        if isinstance(translations, str):
            translations = json.loads(translations)
        if not isinstance(translations, dict):
            continue
        before, after = _digest(row, old), _digest(row, new)
        touched = False
        for entry in translations.values():
            if isinstance(entry, dict) and entry.get("_source") == before:
                entry["_source"] = after
                touched = True
        if touched:
            conn.execute(
                sa.text(
                    "UPDATE products SET translations = CAST(:t AS jsonb) WHERE id = :id"
                ),
                {"t": json.dumps(translations), "id": row["id"]},
            )
            changed += 1
    return changed


def upgrade() -> None:
    op.add_column(
        "products", sa.Column("seo_title", sa.String(length=70), nullable=True)
    )
    op.add_column(
        "products", sa.Column("seo_description", sa.String(length=160), nullable=True)
    )
    restamp(op.get_bind(), old=OLD_FIELDS, new=NEW_FIELDS)

    op.create_table(
        "ai_generations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task", sa.String(length=32), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("lang", sa.String(length=8), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=True),
        sa.Column("model_requested", sa.String(length=64), nullable=False),
        sa.Column("model_served", sa.String(length=64), nullable=True),
        sa.Column("effort", sa.String(length=16), nullable=True),
        sa.Column("prompt_version", sa.String(length=32), nullable=False),
        sa.Column("facts_digest", sa.String(length=64), nullable=True),
        sa.Column("instructions", sa.Text(), nullable=True),
        sa.Column("human_facts", sa.Text(), nullable=True),
        sa.Column("forced", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("stop_reason", sa.String(length=32), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("cache_write_tokens", sa.Integer(), nullable=False),
        sa.Column("cache_read_tokens", sa.Integer(), nullable=False),
        sa.Column("estimated_usd", sa.Numeric(10, 6), nullable=False),
        sa.Column("cost_usd", sa.Numeric(10, 6), nullable=True),
        sa.Column("requested_by_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["requested_by_id"], ["users.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ai_generations_entity", "ai_generations", ["entity_type", "entity_id"]
    )
    op.create_index("ix_ai_generations_created_at", "ai_generations", ["created_at"])
    op.create_index("ix_ai_generations_status", "ai_generations", ["status"])

    op.create_table(
        "ai_drafts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("generation_id", sa.Uuid(), nullable=True),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("lang", sa.String(length=8), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column(
            "fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "facts_used",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "missing_facts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("facts_digest", sa.String(length=64), nullable=True),
        sa.Column(
            "base_values",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "field_states",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by_id", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["generation_id"], ["ai_generations.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["reviewed_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_drafts_entity", "ai_drafts", ["entity_type", "entity_id"])
    op.create_index("ix_ai_drafts_status", "ai_drafts", ["status"])
    op.create_index(
        "uq_ai_drafts_active",
        "ai_drafts",
        ["entity_type", "entity_id", "lang", "kind"],
        unique=True,
        postgresql_where=sa.text("status = 'proposed'"),
    )

    op.create_table(
        "ai_budget_alerts",
        sa.Column("month", sa.String(length=7), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("month", "kind"),
    )


def downgrade() -> None:
    op.drop_table("ai_budget_alerts")
    op.drop_index("uq_ai_drafts_active", table_name="ai_drafts")
    op.drop_index("ix_ai_drafts_status", table_name="ai_drafts")
    op.drop_index("ix_ai_drafts_entity", table_name="ai_drafts")
    op.drop_table("ai_drafts")
    op.drop_index("ix_ai_generations_status", table_name="ai_generations")
    op.drop_index("ix_ai_generations_created_at", table_name="ai_generations")
    op.drop_index("ix_ai_generations_entity", table_name="ai_generations")
    op.drop_table("ai_generations")
    # The translations stamped with the five-field digest go back to the
    # three-field one (the SEO texts disappear with their columns).
    restamp(op.get_bind(), old=NEW_FIELDS, new=OLD_FIELDS)
    op.drop_column("products", "seo_description")
    op.drop_column("products", "seo_title")
