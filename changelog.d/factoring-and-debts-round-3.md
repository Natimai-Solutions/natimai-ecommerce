### Changed

- **API, lists of the blog and of the writing assistant**: `GET /blog/posts`,
  `GET /admin/blog/posts`, `GET /admin/ai/drafts`, `GET /admin/ai/batches`
  and `GET /admin/ai/translations` take `skip` / `limit` and answer
  `{ data, count }`, like every other list, instead of `page` / `size` and
  `{ items, total, page, size }`. The storefront, its RSS feed and the back
  office follow.
- **API, anonymous callers**: a route that needs a sign-in and checks it
  through its router's policy (the generated routes) or in its body
  (`/group/pricing`, `/group/by-type/{type}`) answers 401 to an anonymous
  caller, like the other routes, instead of 403. The codes are unchanged
  (`resource.authentication_required`, `group.authentication_required`).
- `alembic check` compares server defaults too (JSON columns through their
  own comparison: PostgreSQL cannot compare two `json` values). Migration
  `7b2e5d1c9a40` drops the 66 server defaults the database kept from the
  migrations that added these columns and that the models do not declare;
  the models set these values on every insert. No row changes.
- The `tracking.status_changed` event of a parcel moved to its next leg
  carries the name of the leg's status instead of a French literal.

### Fixed

- `alembic downgrade base` left the four enumerated types of the baseline
  behind, and upgrading again failed on them.
- The outbox loading tests were never collected (`validate_outbox.py`) and
  one of them could not pass: they are `test_outbox_loading.py`.

### Added

- Tests: a French text without accents is caught too (two French function
  words outside a quoted label), in raised texts and in the descriptions of
  the OpenAPI schema.
