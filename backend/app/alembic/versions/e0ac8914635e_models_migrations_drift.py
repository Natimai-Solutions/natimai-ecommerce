"""modèles et migrations : résorption des écarts relevés par `alembic check`

Les modèles et les migrations décrivaient deux schémas différents : une
soixantaine d'écarts, donc une base de test (construite depuis les modèles)
qui n'était pas celle de la production (construite par les migrations). La
plupart se corrigent côté modèles, qui déclarent désormais ce que les
migrations ont créé (suppressions en cascade, index, contraintes d'unicité,
colonnes de statut en VARCHAR). Cette migration porte le reste : ce que la
base avait en trop, ou de travers.

- Index redondants : sept colonnes portaient une contrainte d'unicité (donc
  déjà un index unique) **et** un index simple sur la même colonne. L'index
  simple est supprimé.
- `user_preferences.user_id` : index unique **et** contrainte d'unicité ;
  la contrainte, en double, est supprimée.
- `groups.discount_percentage` : `double precision` → `numeric(5, 2)`,
  le type du modèle (un pourcentage, pas un flottant).
- `product_links.created_at` : créée en `timestamp` après la conversion
  générale en `timestamptz` (`f4a8c2e6d9b1`) ; même conversion, les valeurs
  existantes étant de l'UTC.
- `supplier_orders.status` : `varchar` → `varchar(20)`, comme les autres
  colonnes de statut.
- `group_upgrade_requests.status` : la valeur par défaut `'PENDING'` est
  retirée. L'application écrit toujours le statut, sous le nom du membre
  (`'pending'`) : une ligne insérée sans statut aurait reçu une valeur que
  l'application ne sait pas relire.
- `payment_receipts.created_by_id` / `modify_by_id` : les clés étrangères
  vers `users`, présentes sur toutes les autres tables, manquaient. Elles
  sont créées `NOT VALID` puis validées : si des lignes pointent vers un
  utilisateur supprimé, la validation est abandonnée (journalisée) sans faire
  échouer le déploiement, et la contrainte s'applique aux nouvelles écritures.
- Deux commentaires de colonne isolés (aucune autre colonne n'en porte, la
  description vit dans les modèles) sont retirés.

Le retour arrière rétablit l'état précédent.

Revision ID: e0ac8914635e
Revises: 0fc2216f2a22
Create Date: 2026-12-16 10:00:00.000000

"""

import logging

import sqlalchemy as sa
from alembic import op

revision = "e0ac8914635e"
down_revision = "0fc2216f2a22"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

#: Plain indexes on a column whose unique constraint already indexes it.
_REDUNDANT_INDEXES: tuple[tuple[str, str, str], ...] = (
    ("credit_notes", "ix_credit_notes_credit_note_number", "credit_note_number"),
    ("invoices", "ix_invoices_invoice_number", "invoice_number"),
    ("invoices", "ix_invoices_order_id", "order_id"),
    ("price_groups", "ix_price_groups_code", "code"),
    ("spec_definitions", "ix_spec_definitions_key", "key"),
    ("suppliers", "ix_suppliers_code", "code"),
    ("system_settings", "ix_system_settings_key", "key"),
)

#: The audit columns of payment_receipts that had no foreign key.
_RECEIPT_USER_FKS: tuple[tuple[str, str], ...] = (
    ("payment_receipts_created_by_id_fkey", "created_by_id"),
    ("payment_receipts_modify_by_id_fkey", "modify_by_id"),
)

#: The only two column comments of the schema.
_COMMENTS: tuple[tuple[str, str, str], ...] = (
    (
        "payment_methods",
        "max_amount",
        "Maximum transaction amount for this method (NULL = no limit)",
    ),
    (
        "supplier_orders",
        "estimated_delivery",
        "Estimated delivery date returned by the supplier webhook",
    ),
)


def _add_receipt_user_fk(name: str, column: str) -> None:
    """Add the foreign key without reading the table, then validate it.

    A receipt whose author was deleted while nothing forbade it would make a
    plain ADD CONSTRAINT fail, and the deployment with it. NOT VALID enforces
    the key on every later write; the validation of the existing rows runs in
    a savepoint and is given up if one of them is an orphan.
    """
    op.execute(
        f"ALTER TABLE payment_receipts ADD CONSTRAINT {name} "
        f"FOREIGN KEY ({column}) REFERENCES users (id) NOT VALID"
    )
    bind = op.get_bind()
    try:
        with bind.begin_nested():
            bind.execute(
                sa.text(f"ALTER TABLE payment_receipts VALIDATE CONSTRAINT {name}")
            )
    except sa.exc.IntegrityError:
        logger.warning(
            "payment_receipts.%s references users that no longer exist: %s is "
            "left NOT VALID (enforced on new rows only). Clear the orphan "
            "values, then run ALTER TABLE payment_receipts VALIDATE "
            "CONSTRAINT %s.",
            column,
            name,
            name,
        )


def upgrade() -> None:
    for table, index, _column in _REDUNDANT_INDEXES:
        op.drop_index(index, table_name=table, if_exists=True)
    op.drop_constraint(
        "user_preferences_user_id_key",
        "user_preferences",
        type_="unique",
        if_exists=True,
    )

    op.alter_column(
        "groups",
        "discount_percentage",
        type_=sa.Numeric(5, 2),
        existing_type=sa.Double(),
        existing_nullable=True,
        postgresql_using="round(discount_percentage::numeric, 2)",
    )
    op.alter_column(
        "product_links",
        "created_at",
        type_=sa.DateTime(timezone=True),
        existing_type=sa.DateTime(),
        existing_nullable=True,
        postgresql_using="created_at AT TIME ZONE 'UTC'",
    )
    op.alter_column(
        "supplier_orders",
        "status",
        type_=sa.String(length=20),
        existing_type=sa.String(),
        existing_nullable=False,
    )
    op.alter_column(
        "group_upgrade_requests",
        "status",
        server_default=None,
        existing_type=sa.String(length=20),
        existing_nullable=False,
    )

    for name, column in _RECEIPT_USER_FKS:
        _add_receipt_user_fk(name, column)

    for table, column, _comment in _COMMENTS:
        op.execute(f"COMMENT ON COLUMN {table}.{column} IS NULL")


def downgrade() -> None:
    for table, column, comment in _COMMENTS:
        op.execute(f"COMMENT ON COLUMN {table}.{column} IS '{comment}'")

    for name, _column in _RECEIPT_USER_FKS:
        op.drop_constraint(name, "payment_receipts", type_="foreignkey")

    op.alter_column(
        "group_upgrade_requests",
        "status",
        server_default="PENDING",
        existing_type=sa.String(length=20),
        existing_nullable=False,
    )
    op.alter_column(
        "supplier_orders",
        "status",
        type_=sa.String(),
        existing_type=sa.String(length=20),
        existing_nullable=False,
    )
    op.alter_column(
        "product_links",
        "created_at",
        type_=sa.DateTime(),
        existing_type=sa.DateTime(timezone=True),
        existing_nullable=True,
        postgresql_using="created_at AT TIME ZONE 'UTC'",
    )
    op.alter_column(
        "groups",
        "discount_percentage",
        type_=sa.Double(),
        existing_type=sa.Numeric(5, 2),
        existing_nullable=True,
    )

    op.create_unique_constraint(
        "user_preferences_user_id_key", "user_preferences", ["user_id"]
    )
    for table, index, column in _REDUNDANT_INDEXES:
        op.create_index(index, table, [column], unique=False, if_not_exists=True)
