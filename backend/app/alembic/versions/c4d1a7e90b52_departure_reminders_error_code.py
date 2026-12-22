"""rappels de départs groupés : code de l'erreur enregistrée

Un rappel qui n'est pas parti ne gardait que le texte de son erreur, que
l'admin affichait tel quel. Il garde désormais aussi son code (`error_code`)
quand la cause est connue (pas d'adresse de webhook, départ clôturé, adresse
ou redirection refusée) : l'admin le traduit depuis le catalogue partagé des
erreurs d'API ; le texte, en anglais, reste le repli.

Les lignes existantes gardent leur texte, sans code.

Revision ID: c4d1a7e90b52
Revises: ea3052b8c243
Create Date: 2026-12-16 21:30:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = "c4d1a7e90b52"
down_revision = "ea3052b8c243"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "departure_reminders",
        sa.Column("error_code", sa.String(length=100), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("departure_reminders", "error_code")
