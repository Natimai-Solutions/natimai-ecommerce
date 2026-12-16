"""Drop the server defaults the models do not declare

Revision ID: 7b2e5d1c9a40
Revises: c4d1a7e90b52
Create Date: 2026-12-16 22:00:00.000000

Sixty-six columns kept the server default a migration gave them to fill the
existing rows when the column was added. The models set these values
themselves on every insert and declare no server default, so the test
database (built from the models) never had them: ``alembic check`` now
compares server defaults and reported each one. No row changes.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "7b2e5d1c9a40"
down_revision = "c4d1a7e90b52"
branch_labels = None
depends_on = None

#: (table, column, the default the database held).
DEFAULTS: tuple[tuple[str, str, str], ...] = (
    ("addresses", "is_validated", "false"),
    ("blog_post_view_daily", "views", "0"),
    ("brand_highlights", "position", "0"),
    ("category_links", "position", "0"),
    ("credit_note_counters", "last_value", "0"),
    ("currency_rates", "source", "'manual'::character varying"),
    ("discounts", "applies_to_promoted", "true"),
    ("invoice_counters", "last_value", "0"),
    ("orders", "deposit_amount", "'0'::numeric"),
    ("orders", "deposit_fee_amount", "'0'::numeric"),
    ("orders", "discount_amount", "'0'::numeric"),
    ("orders", "pack_discount_amount", "'0'::numeric"),
    ("orders", "payment_plan", "'full'::character varying"),
    ("outbox_handler_failures", "tries", "0"),
    ("payment_attachments", "av_scanned", "false"),
    ("payment_attachments", "is_active", "true"),
    ("payment_attachments", "is_admin_active", "true"),
    ("payment_attachments", "size", "0"),
    ("payment_methods", "deposit_allowed", "true"),
    ("payment_validations", "is_active", "true"),
    ("payment_validations", "is_admin_active", "true"),
    ("payments", "kind", "'full'::character varying"),
    ("places", "dropship_enabled", "false"),
    ("places", "is_main_warehouse", "false"),
    ("price_groups", "deposit_fee_fixed", "'0'::numeric"),
    ("price_groups", "deposit_fee_pct", "'0'::numeric"),
    ("price_groups", "deposit_required", "false"),
    ("price_groups", "discount_pct", "'0'::numeric"),
    ("product_links", "position", "0"),
    ("product_specs", "source", "'icecat'::character varying"),
    ("product_view_daily", "views", "0"),
    ("products", "is_draft", "false"),
    ("products", "published_without_enrichment", "false"),
    ("quote_counters", "last_value", "0"),
    ("refunds", "kind", "'provider'::character varying"),
    ("return_request_lines", "deduction_amount", "'0'::numeric"),
    ("return_requests", "deduction_amount", "'0'::numeric"),
    ("return_requests", "fees_amount", "'0'::numeric"),
    ("return_requests", "postage_wallet_amount", "'0'::numeric"),
    ("return_requests", "return_shipping_amount", "'0'::numeric"),
    ("shipping_routes", "always_available", "false"),
    ("shipping_routes", "is_default_import", "false"),
    ("spec_definitions", "created_at", "now()"),
    ("spec_definitions", "is_active", "true"),
    ("spec_definitions", "updated_at", "now()"),
    ("supplier_orders", "attempts", "0"),
    ("suppliers", "auto_purchase_order", "false"),
    ("suppliers", "created_at", "now()"),
    ("suppliers", "import_as_draft", "false"),
    ("suppliers", "is_active", "true"),
    ("suppliers", "is_domestic", "false"),
    ("suppliers", "sync_enabled", "true"),
    ("suppliers", "sync_interval_hours", "0"),
    ("suppliers", "updated_at", "now()"),
    ("system_settings", "updated_at", "now()"),
    ("task_runs", "consecutive_failures", "0"),
    ("task_runs", "failures", "0"),
    ("task_runs", "runs", "0"),
    ("user_preferences", "marketing_email_enabled", "true"),
    ("user_preferences", "notification_messages", "true"),
    ("user_preferences", "notification_shipping_steps", "true"),
    ("users", "security_stamp", "md5((random())::text)"),
    ("users", "totp_enabled", "false"),
    ("variant_option_values", "position", "0"),
    ("variant_options", "is_color", "false"),
    ("variant_options", "position", "0"),
)


def upgrade() -> None:
    for table, column, _default in DEFAULTS:
        op.alter_column(table, column, server_default=None)


def downgrade() -> None:
    for table, column, default in DEFAULTS:
        op.alter_column(table, column, server_default=sa.text(default))
