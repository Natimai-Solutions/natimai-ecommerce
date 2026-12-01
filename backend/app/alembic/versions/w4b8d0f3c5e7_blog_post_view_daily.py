"""Blog « Conseils » : vues par article et par jour

Revision ID: w4b8d0f3c5e7
Revises: v3a7c9e2b4d6
Create Date: 2026-12-01 12:00:00.000000

Lot 3 du chantier blog : `blog_post_view_daily`, une ligne par article et par
jour, comptée depuis le navigateur comme `product_view_daily` ; l'écran
« Conseils » de l'administration montre les vues de chaque article.
"""

import sqlalchemy as sa
from alembic import op

revision = "w4b8d0f3c5e7"
down_revision = "v3a7c9e2b4d6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "blog_post_view_daily",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("post_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("views", sa.Integer(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["post_id"], ["blog_posts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("post_id", "day", name="uq_blog_post_view_daily_day"),
    )
    op.create_index(
        "ix_blog_post_view_daily_post_id", "blog_post_view_daily", ["post_id"]
    )
    op.create_index("ix_blog_post_view_daily_day", "blog_post_view_daily", ["day"])


def downgrade() -> None:
    op.drop_index("ix_blog_post_view_daily_day", table_name="blog_post_view_daily")
    op.drop_index("ix_blog_post_view_daily_post_id", table_name="blog_post_view_daily")
    op.drop_table("blog_post_view_daily")
