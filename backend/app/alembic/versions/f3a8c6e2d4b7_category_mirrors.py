"""catégories miroirs (mirror_of_id)

Une catégorie miroir est une entrée de menu placée sous son propre parent qui
mène à une catégorie principale rangée ailleurs : « Composants › SSD interne »
renvoie vers « Stockage › SSD interne ». Le miroir ne porte ni produit, ni
sous-catégorie, ni valeur de prix par défaut ; la page, l'URL canonique et le
plan du site restent ceux de la catégorie principale.

``mirror_of_id`` pointe vers la catégorie principale (jamais vers elle-même :
contrainte ``ck_categories_mirror_not_self``).

Revision ID: f3a8c6e2d4b7
Revises: e5b9d3a7c1f2
Create Date: 2026-12-08 12:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = "f3a8c6e2d4b7"
down_revision = "e5b9d3a7c1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "categories",
        sa.Column("mirror_of_id", sa.Uuid(), nullable=True),
    )
    op.create_index("ix_categories_mirror_of_id", "categories", ["mirror_of_id"])
    op.create_foreign_key(
        "fk_categories_mirror_of_id_categories",
        "categories",
        "categories",
        ["mirror_of_id"],
        ["id"],
    )
    op.create_check_constraint(
        "ck_categories_mirror_not_self",
        "categories",
        "mirror_of_id IS NULL OR mirror_of_id <> id",
    )


def downgrade() -> None:
    # Un miroir porte le nom de sa catégorie principale : redevenu une
    # catégorie ordinaire, la synchronisation fournisseur pourrait y ranger
    # des produits. Il ne contient rien : on le supprime.
    op.execute(
        "DELETE FROM category_links WHERE category_id IN (SELECT id FROM categories WHERE mirror_of_id IS NOT NULL)"
    )
    op.execute("DELETE FROM categories WHERE mirror_of_id IS NOT NULL")
    op.drop_constraint("ck_categories_mirror_not_self", "categories", type_="check")
    op.drop_constraint(
        "fk_categories_mirror_of_id_categories", "categories", type_="foreignkey"
    )
    op.drop_index("ix_categories_mirror_of_id", "categories")
    op.drop_column("categories", "mirror_of_id")
