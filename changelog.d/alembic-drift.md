### Changed

- Models and migrations describe the same schema. The models now declare what
  the migrations created (cascading deletes, indexes, unique constraints,
  case-insensitive unique indexes, status columns stored as plain `VARCHAR`),
  and two table models missing from the registry (`CurrencyRate`,
  `ProductSpec`) are back in it. The integration tests, which build their
  schema from the models, run on the schema production has.
- CI runs `alembic check` after `alembic upgrade head`: a model changed
  without its migration, or the reverse, fails the build. The two search
  indexes of the catalogue, which need an extension and a SQL function, are
  left out of the comparison by name (`app/alembic/env.py`).
- Migration `e0ac8914635e`: seven plain indexes that doubled a unique
  constraint, and a unique constraint that doubled a unique index
  (`user_preferences.user_id`), are dropped; `groups.discount_percentage`
  becomes `numeric(5, 2)`; `product_links.created_at` becomes `timestamptz`;
  `supplier_orders.status` is capped at 20 characters; the only two column
  comments of the schema are removed.

### Fixed

- `payment_receipts.created_by_id` and `modify_by_id` had no foreign key to
  `users`: added. The migration validates them when no receipt points to a
  deleted user; otherwise the keys apply to new rows and the migration log
  says how to finish.
- `group_upgrade_requests.status`: the database default (`'PENDING'`) was a
  value the application cannot read back (it stores `'pending'`). Removed: the
  application always writes the status.
