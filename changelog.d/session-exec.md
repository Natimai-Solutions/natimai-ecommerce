### Changed

- Back end, internal: no call to SQLModel's deprecated `session.execute()`
  remains (application and tests); nothing changes for the shop, the back
  office or the API (same SQL, same transactions):
  - selects, sequence numbers (order, conversation and return numbers),
    counts and UPDATE / DELETE / INSERT statements go through
    `session.exec()`;
  - the raw SQL (invoice and credit note counters, read `FOR UPDATE`) and the
    two selects of more than four columns (supplier purchase order per SKU,
    the admin product list's « Vitrine » column) run on
    `session.connection()`, the connection of the session's own transaction;
  - the readiness probe and the start-up database check use
    `session.scalar(text("SELECT 1"))`.
- Checks: `mypy` now enables the `deprecated` error code (a call to an API
  marked `@deprecated` fails `uv run mypy app`), and pytest turns a
  `DeprecationWarning` raised from the application's code into an error
  (third-party warnings are left as they are). pytest-asyncio's fixture loop
  scope is set explicitly (`function`, as before), and the five integration
  modules whose module-wide asyncio mark also covered synchronous tests now
  mark their async tests one by one (no more warnings).
