### Changed

- Back office (internal): promotions, discount codes, currency rates and
  configurations (packs) are built on `useResource` / `CrudPage`; their test
  ids, texts and API calls are unchanged. `useResource` gains `validate` (a
  form check the field rules cannot make, shown in the dialog without calling
  the API) and `CrudPage` `new-testid` and a `<testid>-dialog` test id on its
  dialog.
- Promotions, configurations: the edit dialog now guards unsaved changes like
  the other screens: a modified form no longer closes on Escape or a click
  outside, and Cancel or leaving the screen asks first.
- Promotions, discount codes: a loading or toggle error shows under the title
  with the other notices, above the pricing help, no longer between the help
  and the table.
- Configurations: a loading or delete error is a compact notice under the
  title, as on the other screens.
- Front (internal): no store calls the HTTP client any more. Sign-in, session
  refresh, sign-out and the signup steps go through `src/api/auth.ts` (both
  apps), the back-office products list through `src/api/products.ts` (which
  now holds `ProductPublic` and the other product types), the storefront's
  shop configuration through `src/api/shopConfig.ts`. Same requests, same
  error texts and the same two-factor and token-refresh flows.
