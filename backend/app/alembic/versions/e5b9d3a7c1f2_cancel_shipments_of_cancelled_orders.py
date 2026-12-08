"""Expéditions des commandes déjà annulées : annulées à leur tour

Revision ID: e5b9d3a7c1f2
Revises: c4f8a2d6e1b9
Create Date: 2026-12-08 10:00:00.000000

Annuler une commande n'annulait pas ses expéditions : ses tronçons restaient
« En attente » dans la page Expéditions, avec les boutons Expédier / Livrer.
Le code annule désormais, avec la commande, les tronçons qui ne sont pas
partis ; cette migration fait de même pour les commandes annulées avant lui :
tronçons en attente ou en cours sortis de leur lot et passés « Annulée », lot
resté vide annulé, une ligne d'historique par tronçon. Les colis déjà
expédiés ou livrés ne bougent pas.

Pas de changement de schéma. Le retour arrière remet chaque tronçon dans son
statut et son lot d'avant, d'après l'historique écrit ici.
"""

from alembic import op

revision = "e5b9d3a7c1f2"
down_revision = "c4f8a2d6e1b9"
branch_labels = None
depends_on = None

#: ``changed_by`` of the history rows written here: the downgrade undoes
#: those, never a cancellation made by the application.
_ACTOR = "migration:e5b9d3a7c1f2"


def upgrade() -> None:
    for entity, description in (
        ("route_tracking", "Cancelled with its order"),
        ("consolidation", "Every parcel of the lot was cancelled with its order"),
    ):
        op.execute(
            f"""
            INSERT INTO status_definitions (
                id, is_active, is_admin_active, created_at, entity, code, name,
                description, sequence_order, is_terminal, is_error, ui_color,
                ui_icon
            )
            SELECT gen_random_uuid(), TRUE, TRUE, now(), '{entity}', 'cancelled',
                   'Annulée', '{description}', 90, TRUE, FALSE, 'red', 'block'
            WHERE NOT EXISTS (
                SELECT 1 FROM status_definitions
                WHERE entity = '{entity}' AND code = 'cancelled'
            )
            """
        )

    # The legs to cancel: active, not left (pending / in progress), of an
    # order cancelled, outside any lot or in a lot still waiting.
    op.execute(
        """
        CREATE TEMPORARY TABLE _legs_to_cancel AS
        SELECT t.id, t.status_id, t.consolidation_id
        FROM shipping_route_trackings t
        JOIN orders o ON o.id = t.order_id
        JOIN order_statuses os ON os.id = o.order_status_id
        JOIN status_definitions s ON s.id = t.status_id
        LEFT JOIN shipping_route_tracking_consolidations c
               ON c.id = t.consolidation_id
        LEFT JOIN status_definitions cs ON cs.id = c.status_id
        WHERE t.is_active
          AND os.name = 'Cancelled'
          AND s.code IN ('pending', 'in_progress')
          AND (t.consolidation_id IS NULL OR cs.code = 'pending')
        """
    )
    op.execute(
        f"""
        INSERT INTO shipping_route_tracking_logs (
            id, is_active, is_admin_active, created_at, tracking_id,
            from_status_id, to_status_id, change_type, consolidation_id,
            changed_by, reason, was_auto_advance, required_confirmation
        )
        SELECT gen_random_uuid(), TRUE, TRUE, now(), l.id, l.status_id,
               (SELECT id FROM status_definitions
                WHERE entity = 'route_tracking' AND code = 'cancelled' LIMIT 1),
               'order_cancelled', l.consolidation_id, '{_ACTOR}',
               'Order cancelled', FALSE, FALSE
        FROM _legs_to_cancel l
        """
    )
    op.execute(
        """
        UPDATE shipping_route_tracking_consolidations c
        SET total_orders = GREATEST(c.total_orders - n.legs, 0)
        FROM (
            SELECT consolidation_id, count(*) AS legs
            FROM _legs_to_cancel
            WHERE consolidation_id IS NOT NULL
            GROUP BY consolidation_id
        ) n
        WHERE c.id = n.consolidation_id
        """
    )
    op.execute(
        """
        UPDATE shipping_route_trackings t
        SET status_id = (SELECT id FROM status_definitions
                         WHERE entity = 'route_tracking' AND code = 'cancelled'
                         LIMIT 1),
            consolidation_id = NULL,
            last_status_update = now()
        FROM _legs_to_cancel l
        WHERE t.id = l.id
        """
    )
    # A lot left without any parcel is cancelled too.
    op.execute(
        """
        UPDATE shipping_route_tracking_consolidations c
        SET status_id = (SELECT id FROM status_definitions
                         WHERE entity = 'consolidation' AND code = 'cancelled'
                         LIMIT 1)
        WHERE c.id IN (SELECT DISTINCT consolidation_id FROM _legs_to_cancel
                       WHERE consolidation_id IS NOT NULL)
          AND NOT EXISTS (
              SELECT 1 FROM shipping_route_trackings t
              WHERE t.consolidation_id = c.id AND t.is_active
          )
        """
    )
    op.execute("DROP TABLE _legs_to_cancel")


def downgrade() -> None:
    # Lots cancelled here go back to « en attente ».
    op.execute(
        f"""
        UPDATE shipping_route_tracking_consolidations c
        SET status_id = (SELECT id FROM status_definitions
                         WHERE entity = 'consolidation' AND code = 'pending'
                         LIMIT 1)
        WHERE c.status_id IN (SELECT id FROM status_definitions
                              WHERE entity = 'consolidation'
                                AND code = 'cancelled')
          AND c.id IN (SELECT consolidation_id FROM shipping_route_tracking_logs
                       WHERE changed_by = '{_ACTOR}')
          AND EXISTS (SELECT 1 FROM status_definitions
                      WHERE entity = 'consolidation' AND code = 'pending')
        """
    )
    op.execute(
        f"""
        UPDATE shipping_route_tracking_consolidations c
        SET total_orders = c.total_orders + n.legs
        FROM (
            SELECT consolidation_id, count(*) AS legs
            FROM shipping_route_tracking_logs
            WHERE changed_by = '{_ACTOR}' AND consolidation_id IS NOT NULL
            GROUP BY consolidation_id
        ) n
        WHERE c.id = n.consolidation_id
        """
    )
    op.execute(
        f"""
        UPDATE shipping_route_trackings t
        SET status_id = l.from_status_id,
            consolidation_id = l.consolidation_id
        FROM shipping_route_tracking_logs l
        WHERE l.tracking_id = t.id
          AND l.changed_by = '{_ACTOR}'
          AND t.status_id = l.to_status_id
        """
    )
    op.execute(
        f"DELETE FROM shipping_route_tracking_logs WHERE changed_by = '{_ACTOR}'"
    )
    # The `cancelled` statuses stay: the seed recreates them at every deploy.
