"""rédaction IA (lot 4) : points forts (`features`) traduits

``features`` joins the translated fields of a product
(``content_i18n.PRODUCT_FIELDS``), as a list field: its items are joined in
the source digest. That changes the digest of every product, so every
translation would read « stale ». The upgrade re-stamps ``_source`` of the
entries whose stored digest equals the digest of the five former fields
(they were up to date: their highlights were not translated yet, which is
what they were before); the others stay stale, as before. No column
changes. Both digest functions are frozen here: the migration must not
follow later changes of the application code.

Revision ID: e7b3c9d1f5a2
Revises: d4b8e2a6c1f3
Create Date: 2026-12-02 18:00:00.000000

"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "e7b3c9d1f5a2"
down_revision = "d4b8e2a6c1f3"
branch_labels = None
depends_on = None

OLD_FIELDS = ("name", "description", "long_description", "seo_title", "seo_description")
NEW_FIELDS = (*OLD_FIELDS, "features")
LIST_FIELDS = frozenset({"features"})


def _items(value: Any) -> list[str]:
    if value is None:
        return []
    raw = value.splitlines() if isinstance(value, str) else value
    if not isinstance(raw, list | tuple):
        return []
    return [str(item).strip() for item in raw if str(item or "").strip()]


def _digest(values: Mapping[str, Any], fields: Sequence[str]) -> str:
    """Frozen copy of ``content_i18n.source_digest`` (2026-12-02, lot 4)."""
    parts = []
    for field in fields:
        value = values.get(field)
        if field in LIST_FIELDS:
            parts.append("\x1e".join(_items(value)))
        else:
            parts.append(str(value or "").strip())
    joined = "\x1f".join(parts)
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:16]  # noqa: S324


def restamp(
    conn: sa.engine.Connection, *, old: Sequence[str], new: Sequence[str]
) -> int:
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
        if before == after:
            continue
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


def _drop_translated_features(conn: sa.engine.Connection) -> None:
    """Downgrade: the translated highlights go (the former code would keep
    a list it cannot read)."""
    conn.execute(
        sa.text(
            "UPDATE products SET translations = ("
            "  SELECT COALESCE(jsonb_object_agg(lang, entry - 'features'), '{}'::jsonb)"
            "  FROM jsonb_each(translations) AS t(lang, entry)"
            ") WHERE translations::text LIKE '%\"features\"%'"
        )
    )


def upgrade() -> None:
    restamp(op.get_bind(), old=OLD_FIELDS, new=NEW_FIELDS)


def downgrade() -> None:
    bind = op.get_bind()
    # Up to date with the highlights → up to date without them.
    restamp(bind, old=NEW_FIELDS, new=OLD_FIELDS)
    _drop_translated_features(bind)
