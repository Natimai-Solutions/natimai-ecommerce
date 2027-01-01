"""Lots créés à la commande : tronçons rendus à « À grouper »

Revision ID: c6d1f8a3b7e2
Revises: 7b2e5d1c9a40
Create Date: 2027-01-01 21:00:00.000000

Chaque commande naissait avec son propre lot, d'un seul colis (code « pf-… ») :
ses étapes d'import n'apparaissaient donc jamais dans « Colis à grouper », et
deux commandes ne pouvaient pas voyager ensemble. Le checkout n'en crée plus ;
cette migration retire ceux des commandes en cours : un lot automatique encore
en attente, d'un colis au plus, sans historique, est supprimé et son tronçon
redevient libre. Un lot qui a servi (parti, complété à la main, cité par
l'historique) ne bouge pas.

Pas de changement de schéma. Le retour arrière ne recrée pas ces lots : le code
d'avant traite un tronçon sans lot comme les autres.
"""

from alembic import op

revision = "c6d1f8a3b7e2"
down_revision = "7b2e5d1c9a40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        r"""
        CREATE TEMPORARY TABLE _checkout_lots ON COMMIT DROP AS
        SELECT c.id
        FROM shipping_route_tracking_consolidations c
        JOIN status_definitions s ON s.id = c.status_id
        WHERE c.consolidation_code ~ '^pf-[0-9a-f]{8}-[0-9]+$'
          AND c.notes LIKE 'Auto-created from checkout %'
          AND s.code = 'pending'
          AND (SELECT count(*) FROM shipping_route_trackings t
               WHERE t.consolidation_id = c.id) <= 1
          AND NOT EXISTS (SELECT 1 FROM shipping_route_tracking_logs l
                          WHERE l.consolidation_id = c.id)
          AND NOT EXISTS (SELECT 1 FROM grouped_departures d
                          WHERE d.consolidation_id = c.id)
        """
    )
    op.execute(
        """
        UPDATE shipping_route_trackings
        SET consolidation_id = NULL
        WHERE consolidation_id IN (SELECT id FROM _checkout_lots)
        """
    )
    op.execute(
        """
        DELETE FROM shipping_route_tracking_consolidations
        WHERE id IN (SELECT id FROM _checkout_lots)
        """
    )
    op.execute("DROP TABLE _checkout_lots")


def downgrade() -> None:
    pass
