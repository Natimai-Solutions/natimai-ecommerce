### Changed

- Back office (internal): CRUD screens are built on `useResource` (list
  loading where the latest call wins, error and success notices, the create /
  edit dialog and its form, save, confirmed deletion, row actions, the
  unsaved-changes guard, the `common.*_failed` fallbacks) and `CrudPage`
  (header with Refresh and « New », notices, table whose name column opens
  the record, edit / delete row actions, the dialog). Carriers, customs rates,
  canned replies and specification definitions use them; their test ids,
  texts and API calls are unchanged.
- Canned replies: the edit dialog now guards unsaved changes like the other
  screens: a modified form no longer closes on Escape or a click outside, and
  Cancel or leaving the screen asks first.
- Specification definitions: disabling a definition asks through the back
  office's standard confirmation (same title, the key, a red « Disable »)
  instead of a dialog of its own.
- Carriers: the introduction sits under the title, as on the other screens.
- Tests (internal): vitest runs three projects (shared, frontend, admin), each
  resolving `@/…` to its own app, so an admin test imports the admin's
  modules, no longer the storefront's.
