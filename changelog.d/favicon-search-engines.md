### Fixed

- Storefront: the site icon chosen in the back-office is now usable by search
  engines. It is derived in 48 and 96 px too (Google shows a favicon only in a
  multiple of 48 px; only 16 and 32 px were declared), the storefront links the
  48, 96 and 192 px sizes, and it serves them from its own origin
  (`/branding/{id}/icon-{size}.png`, relayed from the API) instead of the API's
  host. `/favicon.ico`, the address crawlers and old browsers try first, now
  gives the chosen icon (48 px PNG) instead of the bundled one, which stays the
  fallback while no icon is chosen or the API cannot be reached.
