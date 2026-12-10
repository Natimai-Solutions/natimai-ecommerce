### Changed

- Frontends (internal): the api modules call the API through `http`, a
  `BaseApi` from `@app/api-client` (`createBaseApi`, `verifyResult`) that
  returns the response body: `get` / `post` / `put` / `patch` / `delete` with
  axios' arguments, `list` and `page` for `{ data, count }` lists, `save`
  (create or update), `getOrNull` (a 404 is « none ») and `download` (an
  authenticated file saved under its name). The copies of the blob download,
  the « create or update » ternaries and the hand-written list envelopes are
  gone; every download now attaches its link before the click, as most did.
- Frontends (internal): one reading of API errors in `@app/utils`
  (`parseApiError`, `apiErrorCode`, `apiErrorStatus`, `apiErrorMessageIn`).
  The admin's `extractApiError` and the storefront's `apiErrorMessage` wrap
  it and now behave alike: the catalogue's text of the code, else the
  server's first non-blank text (`error.message`, `detail`, then `message`),
  else the 404 / 403 fallbacks given. The hand-read `err.response` casts are
  replaced by `apiErrorCode` / `apiErrorStatus`.
- Shared packages (internal): each has a `typecheck` script (`tsc`, their
  tests included), run by `pnpm typecheck` and by the CI.

### Fixed

- Product page: a refused wishlist change or stock alert shows the error in
  the interface language (the catalogue's text), no longer the server's
  English message.
