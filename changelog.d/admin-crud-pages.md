### Changed

- Back office (internal): promotions, discount codes and currency rates are
  built on `useResource` / `CrudPage`; their test ids, texts and API calls are
  unchanged. `useResource` gains `validate` (a form check the field rules
  cannot make, shown in the dialog without calling the API) and `CrudPage`
  `new-testid` and a `<testid>-dialog` test id on its dialog.
- Promotions: the edit dialog now guards unsaved changes like the other
  screens: a modified form no longer closes on Escape or a click outside, and
  Cancel or leaving the screen asks first.
- Promotions, discount codes: a loading or toggle error shows under the title
  with the other notices, above the pricing help, no longer between the help
  and the table.
