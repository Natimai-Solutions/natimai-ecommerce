"""statuts : une seule ligne active par clé (index uniques partiels)

Statuts de commande (par nom), de paiement (par nom) et d'expédition (par
entité et code) : deux créations simultanées d'un même statut manquant
pouvaient l'insérer deux fois. Un index unique partiel sur la clé des lignes
actives (celles que lit la recherche du statut) l'interdit désormais ; un
statut désactivé par un admin garde sa clé à côté du statut actif.

Avant de créer les index, les doublons actifs déjà en base sont fusionnés :
la ligne la plus ancienne est gardée (``created_at``, une ligne sans date
d'abord, puis ``id``), chaque clé étrangère qui pointait vers un doublon est
reportée sur elle (les colonnes sont lues dans le catalogue de la base, pas
listées à la main), puis les doublons sont supprimés.

Le retour arrière supprime les index. La fusion n'est pas défaite : les
doublons supprimés ne reviennent pas, les lignes qui les référençaient
gardent la ligne conservée.

Revision ID: 0fc2216f2a22
Revises: e8a4c2f6b1d3
Create Date: 2026-12-15 10:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = "0fc2216f2a22"
down_revision = "e8a4c2f6b1d3"
branch_labels = None
depends_on = None

#: Each status table: its key, the rows its lookup reads (active), the index.
_KEYS: tuple[tuple[str, tuple[str, ...], str, str], ...] = (
    ("order_statuses", ("name",), "is_active", "ux_order_statuses_name_active"),
    (
        "payment_status",
        ("name",),
        "is_active AND is_admin_active",
        "ux_payment_status_name_active",
    ),
    (
        "status_definitions",
        ("entity", "code"),
        "is_active",
        "ux_status_definitions_entity_code_active",
    ),
)


def _referencing_columns(table: str) -> list[tuple[str, str]]:
    """Every (table, column) a foreign key points from at ``table``, as the
    database catalogue declares them (quoted, ready for SQL)."""
    rows = (
        op.get_bind()
        .execute(
            sa.text(
                """
                SELECT format('%I.%I', ns.nspname, src.relname),
                       format('%I', att.attname),
                       cardinality(con.conkey)
                FROM pg_constraint con
                JOIN pg_class src ON src.oid = con.conrelid
                JOIN pg_namespace ns ON ns.oid = src.relnamespace
                JOIN pg_attribute att
                  ON att.attrelid = con.conrelid AND att.attnum = con.conkey[1]
                WHERE con.contype = 'f'
                  AND con.confrelid = CAST(:table AS regclass)
                ORDER BY 1, 2
                """
            ),
            {"table": table},
        )
        .all()
    )
    composite = [f"{source}.{column}" for source, column, size in rows if size != 1]
    if composite:
        raise RuntimeError(
            f"Composite foreign keys to {table} cannot be repointed here: {composite}"
        )
    return [(source, column) for source, column, _ in rows]


def _merge_duplicates(table: str, key: tuple[str, ...], active: str) -> None:
    """Keep the oldest active row of each key, repoint every reference to
    the others onto it, delete the others."""
    op.execute(
        f"""
        CREATE TEMPORARY TABLE _status_duplicates AS
        SELECT id AS duplicate_id, kept_id FROM (
            SELECT id, first_value(id) OVER (
                PARTITION BY {", ".join(key)}
                ORDER BY created_at ASC NULLS FIRST, id ASC
            ) AS kept_id
            FROM {table}
            WHERE {active}
        ) ranked
        WHERE id <> kept_id
        """
    )
    for source, column in _referencing_columns(table):
        op.execute(
            f"""
            UPDATE {source} AS r SET {column} = d.kept_id
            FROM _status_duplicates d
            WHERE r.{column} = d.duplicate_id
            """
        )
    op.execute(
        f"DELETE FROM {table} WHERE id IN (SELECT duplicate_id FROM _status_duplicates)"
    )
    op.execute("DROP TABLE _status_duplicates")


def upgrade() -> None:
    for table, key, active, index in _KEYS:
        _merge_duplicates(table, key, active)
        op.create_index(
            index,
            table,
            list(key),
            unique=True,
            postgresql_where=sa.text(active),
        )


def downgrade() -> None:
    for table, _key, _active, index in reversed(_KEYS):
        op.drop_index(index, table_name=table)
