"""référentiel des options de variantes

Les options d'une variante étaient un texte libre (``products.variant_options``
= ``{"Couleur": "Noir"}``), d'où « Couleur » / « couleur », « Noir » / « noir »
et un sélecteur vitrine éclaté. Deux tables portent désormais les options
permises et leurs valeurs, leur ordre, leurs traductions et une pastille de
couleur ; les variantes gardent le texte (paniers, commandes et factures n'en
lisent pas plus), qui doit appartenir au référentiel.

Reprise : le référentiel est rempli avec les options et valeurs déjà saisies,
les écritures qui ne diffèrent que par la casse ou les espaces étant réunies
sous l'écriture la plus fréquente, et les variantes réécrites avec elle. Les
doublons d'orthographe (« Couleurs » / « Couleur ») se fusionnent ensuite
dans l'écran du référentiel.

Revision ID: a7c3e9f1b5d8
Revises: f3a8c6e2d4b7
Create Date: 2026-12-08 18:00:00.000000

"""

import json
import uuid
from collections import Counter

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a7c3e9f1b5d8"
down_revision = "f3a8c6e2d4b7"
branch_labels = None
depends_on = None

#: Noms d'option dont les valeurs reçoivent une pastille de couleur.
_COLOR_NAMES = {"couleur", "couleurs", "coloris", "color", "colour"}


def _fold(text: str) -> str:
    return " ".join(text.split()).casefold()


def _clean(text: str) -> str:
    return " ".join(str(text).split())[:60]


def upgrade() -> None:
    op.create_table(
        "variant_options",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_color", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column(
            "translations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ux_variant_options_name_ci",
        "variant_options",
        [sa.text("lower(name)")],
        unique=True,
    )
    op.create_table(
        "variant_option_values",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("option_id", sa.Uuid(), nullable=False),
        sa.Column("value", sa.String(length=60), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("swatch", sa.String(length=7), nullable=True),
        sa.Column(
            "translations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["option_id"], ["variant_options.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_variant_option_values_option_id"),
        "variant_option_values",
        ["option_id"],
    )
    op.create_index(
        "ux_variant_option_values_value_ci",
        "variant_option_values",
        ["option_id", sa.text("lower(value)")],
        unique=True,
    )
    _seed()


def _seed() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT id, variant_options FROM products "
            "WHERE variant_options IS NOT NULL ORDER BY created_at, id"
        )
    ).all()
    variants: list[tuple[uuid.UUID, dict[str, str]]] = []
    for row_id, raw in rows:
        options = json.loads(raw) if isinstance(raw, str) else raw
        if isinstance(options, dict) and options:
            variants.append(
                (row_id, {_clean(k): _clean(v) for k, v in options.items()})
            )
    if not variants:
        return
    # Écriture retenue : la plus fréquente, sinon la première rencontrée.
    name_spellings: dict[str, Counter[str]] = {}
    value_spellings: dict[str, dict[str, Counter[str]]] = {}
    for _, options in variants:
        for name, value in options.items():
            if not name or not value:
                continue
            name_spellings.setdefault(_fold(name), Counter())[name] += 1
            value_spellings.setdefault(_fold(name), {}).setdefault(
                _fold(value), Counter()
            )[value] += 1
    canonical_name = {k: c.most_common(1)[0][0] for k, c in name_spellings.items()}
    canonical_value = {
        k: {v: c.most_common(1)[0][0] for v, c in values.items()}
        for k, values in value_spellings.items()
    }
    options_table = sa.table(
        "variant_options",
        sa.column("id", sa.Uuid()),
        sa.column("name", sa.String()),
        sa.column("position", sa.Integer()),
        sa.column("is_color", sa.Boolean()),
        sa.column("created_at", sa.DateTime()),
        sa.column("updated_at", sa.DateTime()),
    )
    values_table = sa.table(
        "variant_option_values",
        sa.column("id", sa.Uuid()),
        sa.column("option_id", sa.Uuid()),
        sa.column("value", sa.String()),
        sa.column("position", sa.Integer()),
        sa.column("created_at", sa.DateTime()),
        sa.column("updated_at", sa.DateTime()),
    )
    now = sa.func.now()
    for position, (folded, name) in enumerate(canonical_name.items()):
        option_id = uuid.uuid4()
        op.execute(
            options_table.insert().values(
                id=option_id,
                name=name,
                position=position,
                is_color=folded in _COLOR_NAMES,
                created_at=now,
                updated_at=now,
            )
        )
        for value_position, value in enumerate(canonical_value[folded].values()):
            op.execute(
                values_table.insert().values(
                    id=uuid.uuid4(),
                    option_id=option_id,
                    value=value,
                    position=value_position,
                    created_at=now,
                    updated_at=now,
                )
            )
    # Les variantes reprennent l'écriture retenue.
    for row_id, options in variants:
        rewritten: dict[str, str] = {}
        for name, value in options.items():
            folded = _fold(name)
            if folded not in canonical_name or not value:
                continue
            key = canonical_name[folded]
            rewritten.setdefault(key, canonical_value[folded][_fold(value)])
        bind.execute(
            sa.text("UPDATE products SET variant_options = :options WHERE id = :id"),
            {"options": json.dumps(rewritten, ensure_ascii=False), "id": row_id},
        )


def downgrade() -> None:
    # Les variantes gardent leur texte : seul le référentiel disparaît.
    op.drop_index("ux_variant_option_values_value_ci", "variant_option_values")
    op.drop_index(op.f("ix_variant_option_values_option_id"), "variant_option_values")
    op.drop_table("variant_option_values")
    op.drop_index("ux_variant_options_name_ci", "variant_options")
    op.drop_table("variant_options")
