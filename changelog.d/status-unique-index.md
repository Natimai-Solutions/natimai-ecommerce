### Added

- Status tables: a partial unique index on the key of the active rows —
  order statuses by name, payment statuses by name (active: `is_active` and
  `is_admin_active`, as their lookup reads them), shipping statuses by entity
  and code. A status an admin deactivated keeps its key beside the active one
  created again; two active rows never share it.
- `get_or_create_status` creates a missing status in a savepoint: when another
  transaction creates the same status at the same instant, the index refuses
  the second row once the first transaction has committed, only the savepoint
  is rolled back, and the row the first one created is returned. Two first
  creations of a status no longer insert it twice.
- API error `status.key.conflict` (409): the generated admin routes of the
  order statuses (`/order-status`) and shipping statuses
  (`/shipping/status_definition`) refuse to create, rename or reactivate a
  status while another active one has its name (or entity and code).

### Changed

- Deploy: migration `0fc2216f2a22` merges the active duplicates already in the
  three tables before creating the indexes — the oldest row of each key is
  kept (an undated row first), every foreign key pointing at a duplicate
  (orders, payments, shipment legs, lots, tracking history) is moved onto it,
  the duplicates are deleted. Its downgrade drops the indexes only: the merge
  is not undone.
- Back end: a CRUD commit refused by a constraint raises the
  `IntegrityError` itself (after the rollback), no longer a
  `CrudOperationError`, so a route can answer it; `BaseRouter.write_conflict`
  turns it into the answer of a generated create or update.
