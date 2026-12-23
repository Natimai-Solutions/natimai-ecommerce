# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions are git tags
`vMAJOR.MINOR.PATCH` with a matching GitHub release. Changes not yet released
are also in [`changelog.d/`](changelog.d/README.md), one file per pull request. The **Deploy** workflow
takes a tag as its `ref`.

## [Unreleased]

## [1.0.6] - 2026-12-23

### Added

- Admin → Settings → Prices: a "Recalculate prices" button queues the
  recalculation of the price the catalogue shows for every product
  (`POST /admin/pricing/refresh`), instead of waiting for the nightly run or
  editing a pricing setting to provoke it.

### Fixed

- `scripts/deploy/edge.sh`: the direct path's certificate check failed on a
  server whose `date` is BusyBox's (Alpine Linux), which cannot read the date
  `openssl x509 -enddate` gives: the certificate was reported as expiring in
  a negative number of days and the direct path as down. The 21-day threshold
  is now tested by `openssl x509 -checkend`, and the days left come from the
  ISO form of the date (`-dateopt iso_8601`) when `date` refuses the other;
  the expiry date is shown as is.
- The listing could show another price than the product page after an
  upgrade. The page prices live; the listing, the search and the price sorts
  read the stored price (`sale_price_cached`), which was only recomputed on
  a write or at night. A version that changed a pricing default with no
  write (rounding by 100) left 163 754 F in the listing and 163 800 F on the
  page until the nightly refresh. The worker now compares, when it starts,
  the pricing parameters in force with those the stored prices were computed
  with, and re-prices the catalogue when they differ (once after this
  upgrade). A change of the formula itself is declared by
  `PRICING_FORMULA_VERSION` (`app/tasks/pricing_tasks.py`).

## [1.0.5] - 2026-12-16

### Added

- Tests: a French text without accents is caught too (two French function
  words outside a quoted label), in raised texts and in the descriptions of
  the OpenAPI schema.
- Back-end tests: shared factories (`app/tests/factories.py`: `build_*`
  unsaved, `make_*` added and flushed, unique values, `actor()`, `bearer()`
  with a real token, statuses through `get_or_create_status`) and route
  helpers (`app/tests/utils/routes.py`). The 24 local superuser seeds, the
  93 copies of `anyio_backend`, the 3 of the rate-limit switch and the local
  guard readers now use them.
- A test over every API route, without a database (any database access fails
  it): an anonymous caller gets 401, a customer 403 on the back office, a team
  member 403 outside the roles of each guard (the grid built from the role
  constants), the generated CRUD routes follow their policy, an unknown sort
  is refused with 400 `query.order_by_not_allowed`, and every route is
  classified (the open ones listed one by one), so a new route must declare
  who may call it.
- A test on a real database over HTTP: on each of the 55 routes taking a row
  its caller owns, another customer gets the same 404 as for a made-up id (a
  new such route fails until it is listed), while the owner reads it.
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
- Back end: the admin lists that paginated by hand go through the shared
  `pagination()` / `sorting()` dependencies and `fetch_page()`
  (`app/api/pagination.py`) and answer a `Page[T]` envelope: the audit log,
  orders, returns, users, gift cards, reviews to moderate, addresses, stock
  and restock, supplier orders, payments, conversations and invoices, plus
  the customer's invoices and the group lists. Query parameters, bounds and
  JSON shapes are unchanged, except that `GET /invoices/me` and the group
  lists now cap `limit` (200 and 500; the screens ask for 50 and 100).
- The count of these lists is made once, on the filtered statement without
  its order (the copies of the joins and filters for the count are gone).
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
- The API no longer answers in French where it still did. Validation
  messages of the settings, the shop's opening hours, manual specifications,
  price overrides, pricing parameters, related products, payment currencies
  and carrier tracking links, the refusal of a private address, and the
  messages a payment provider returns after a capture, a refund or a PayZen
  notification are in English, like the rest of the API. A test fails on a
  raised text written in French.
- Supplier orders record why they failed as an error code with its values
  (`error_code`, `error_details`, migration `ea3052b8c243`), next to the
  text. The back office translates the code and the status of the order
  instead of showing the server's text. New codes:
  `supplier.order.no_lines`, `supplier.order.no_integration`,
  `supplier.order.no_delivery_address`.
- Payment method types: the back office translates their name
  (`method.type_labels` in its own language files); the API's `type_label`
  is the English fallback.
- The descriptions of the supplier models in the OpenAPI schema are in
  English.
- Back end, internal reorganisation of the checkout; nothing changes for the
  shop, the back office or the API (same OpenAPI, same error codes, same
  amounts, transactions, log events and metrics):
  - order creation (`POST /cart/checkout`) moves out of
    `app/api/routes/cart.py` into `features/order/services/checkout.py`
    (`place_order`); the route keeps its rate limit and only calls it;
  - what a checkout bills (`CheckoutQuote`, the promo code, the throttle of
    refused codes, `GET /cart/me/checkout-quote`) moves to
    `features/order/services/checkout_pricing.py`, the delivery routes and
    delivery-mode prices to `features/order/services/checkout_shipping.py`,
    the stock reservation to `features/order/services/stock_reservation.py`
    and the creation of the order's journey (trackings) to
    `features/shipping/services/order_journey.py`;
  - the pricing of a cart line moves to `features/cart/services/line_pricing.py`
    and the issued quote installed in the cart to
    `features/cart/services/quote_cart.py`: the packs and quote-request routes
    no longer import the cart router;
  - the `order.created` event name is defined once
    (`features/order/events.py`), and the reason of a local stock reservation
    is built from the marker the stock release reads;
  - the cart router goes from about 5,100 to 1,800 lines;
  - operations: the checkout's log lines (`checkout_completed`,
    `checkout_failed`, `checkout_replayed` and its warnings) keep their text,
    but their `logger` field now names the new module
    (`app.features.order.services.checkout`, `…checkout_pricing`,
    `app.features.shipping.services.order_journey`) instead of
    `app.api.routes.cart`: a log filter or alert on the old name must follow.
- CI: the end-to-end job, which builds the storefront and back-office images,
  also runs when a pull request changes only `tsconfig.base.json`: the images
  copy it, since the shared packages they compile extend it.
- CodeQL reads `.github/codeql/codeql-config.yml`: test code is not analysed,
  and `py/log-injection` and `py/cyclic-import` are left out (the reasons are
  in the file).
- AI writing: the types the content types exchange with the pipeline
  (`Issue`, `TranslationSource`) live in a leaf module, `contracts.py`.
- Groups: a group no longer loads its members and its rules with it (nothing
  read them).
- Back end: the generic CRUD routes (`BaseRouter`) state who may call them
  with a `Policy` (`app/api/policy.py`) instead of the 21 local `Auth`
  classes and their eight booleans: an access per action (`PUBLIC`,
  `AUTHENTICATED`, `SUPERUSER`, or `roles(...)` for back-office team roles,
  refused with `auth.role.forbidden` to a team member of another role), who
  may pass `include_archived=true` (superusers by default) and an optional
  row scope for non-superusers. Every router keeps the access it had; the
  error codes and statuses are unchanged (403
  `resource.authentication_required` / `resource.superuser_required` /
  `resource.permission_denied`), except for an anonymous read of the
  generated `GET /wishlist/` routes: it is now asked to sign in
  (`resource.authentication_required`, like every other closed route)
  instead of `resource.superuser_required`.
- `include_archived=true` from someone the policy does not allow is ignored:
  a signed-in customer no longer lists the switched-off places of
  `GET /place/` (only the back office's superuser screens send the flag).
- The generic lists (`GET /brand/`, `/category/`, `/place/`, `/product/`,
  `/discount/`, `/shipping/route/`… 22 routers) take `sort_by` and
  `descending`, checked against the columns each router offers (published in
  the API schema); `order_by` stays accepted as the former name of `sort_by`.
  A sort outside the list is refused with 400 `query.order_by_not_allowed`;
  the id always breaks ties, so a page no longer shifts between two calls on
  equal values (the public product list had no order at all).
- `GET /order/` lists a customer's own active orders through the same
  generic list (a policy scope), with the sort parameters of the other lists.
- Back end groundwork for the server-side lists: `Page[T]`
  (`app/features/base/page.py`, the `{data, count}` envelope, both fields
  required in the schema) and the `pagination()` / `sorting()` dependencies
  and `fetch_page()` of `app/api/pagination.py`.
- Storefront SSR server: Express 5.3 (was 4.22), with `@types/express` 5.0
  (also in the root `pnpm.overrides` entry). The page catch-all route is
  written `{*path}`, the route syntax of Express 5 (path-to-regexp 8), as in
  Quasar's own Express template; pages, nested paths, `robots.txt`,
  `sitemap.xml`, the RSS feed, `/favicon.ico`, `/branding/…` and the static
  files are routed as before. Static files now go out with the media types of
  `mime-types` 3: `text/javascript` for scripts (was
  `application/javascript`), `image/vnd.microsoft.icon` for the bundled
  `favicon.ico` (was `image/x-icon`). Dependabot keeps leaving the next
  Express major to a change of its own.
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
- Backend HTTP client: the app's outbound calls (OAuth, captcha, Mailgun,
  Slack, PayPal, PayZen, supplier file feeds, the SSRF-guarded transport) use
  `httpx2` instead of `httpx`, the client FastAPI's test client and the
  Anthropic SDK already use. TLS certificates are now checked against the
  system store (truststore), so the backend image installs `ca-certificates`
  explicitly; `SSL_CERT_FILE` / `SSL_CERT_DIR` still override it.
- `GET /orders/me` answers a page envelope, `{data, count}` (`MyOrdersPage`),
  instead of a bare array: `count` is the number of the customer's orders,
  whatever the page. Its `limit` is now capped at 200 (it was unbounded; the
  account screens ask for 5 and 10). The storefront's order history reads
  the envelope and shows « more » while it has fewer orders than `count`
  (it used to fetch one row too many to find out).
- `GET /admin/media` takes `skip` instead of `offset`, like every other list
  (the back office's media library is adapted).
- `GET /admin/carts/abandoned` gains `count`, the number of open carts
  (also `counters.open`).
- Back end: the lists still paginated by hand go through the shared
  `pagination()` dependency and `fetch_page()` (`app/api/pagination.py`): the
  abandoned carts, the media library, a user's reviews and a product's
  reviews, a user's wishlists and the public wishlists, the customer's
  addresses (`/users/me/addresses`, `/users/{user_id}/addresses`), the
  customer's orders and credit notes, the admin credit notes and quote
  requests, and the bare lists of `/order/user/{id}`, `/order/status/{id}`,
  `/order_line/product/{id}` and `/reviews/product/{id}`. Their defaults and
  bounds are unchanged, except that `GET /invoices/me/credit-notes` now caps
  `limit` at 200 and refuses a negative `skip` (both were unchecked).
- The `{data, count}` envelopes of the API (`BrandsPublic`, `OrdersPublic`,
  `AddressesPublic`… 54 classes) are `Page[T]` subclasses: they keep their
  names and extra fields, and `data` is now required in the API schema (it
  always came filled).
- A customer's addresses are listed oldest first (they had no order), and
  every one of these lists breaks ties on the id: a row no longer appears on
  two pages, or on none, between two calls.
- Frontends: Node 26, the LTS line « Lithium » since 28 October 2026, in the
  storefront and back-office images (`node:26-alpine`, was `node:24-alpine`)
  and in the CI (`node-version: 26`); `@types/node` 26. Node 26 no longer
  ships corepack: the images install pnpm with npm, at the version of the
  root `packageManager` (10.0.0). The storefront's runner no longer deletes
  corepack and yarn, which the Node 26 images do not contain.
- Docs: the README and the contribution guide ask for Node 26 (was « Node
  22+ »); the deployment guide's example base images are the current ones
  (`node:26-alpine`, `python:3.14-slim`).
- Back end, internal reorganisation of the checkout; nothing changes for the
  shop, the back office or the API (same OpenAPI, same error codes, same
  amounts, transactions, locks, log events and metrics):
  - `place_order` (`features/order/services/checkout.py`, `POST /cart/checkout`)
    is split into named steps that read in order: the cart to order (rebuilt
    from an issued quote), its lock, its lines, the pricing, the terms of
    sale, then in the order transaction the order and its idempotency key,
    the promo code's use, the stock reservation and order lines, the journey,
    the payment, the cart closed, the `order.created` event and the commit,
    and after it the provider's call;
  - the support e-mail of a quote request (rendering and sending) moves out
    of the cart router into `features/cart/services/quote_email.py`: the
    page quote route (`quote_direct.py`) no longer imports the cart router.
- Backend dependencies: every direct dependency is capped at its next major
  (next minor for a 0.x version), so a lock refresh can no longer pull an
  untested major; Dependabot raises the cap in its own pull request.
  `sqlalchemy[asyncio]` is declared directly (capped below 2.1) so greenlet,
  which every async session call goes through, stays installed.
- Settings, modules and legal identity: the API serves their labels,
  descriptions, categories and units in English, and the back office
  translates them by key from its own files
  (`admin-frontend/src/i18n/settingsCatalog/{fr,en}.json`). A setting whose
  wording depends on the territory carries a `text_key`. A test checks that
  both languages hold the same entries and that the English one matches the
  server word for word.
- Recorded errors are codes the back office translates: a refused webhook
  address or redirect (`webhook.url_refused`, `webhook.redirect_refused`)
  and the reminders of a grouped departure
  (`departure.reminder.no_webhook_url`, `departure.reminder.departure_closed`,
  new column `error_code`, migration `c4d1a7e90b52`).
- Margin preview: its note is a code (`note_code`, `note_details`) the back
  office translates; `note` is the English fallback.
- Lines the operator reads in a journal (task runs, abandoned or dismissed
  outbox events, shipping legs, consolidation, gift card notes, payment
  amount mismatch) and the output of the release readiness script are
  operator messages, in the operator's language.
- Reasons written on a store credit, loyalty or gift card movement are
  worded in the customer's language when they are recorded, instead of
  always in French. Movements already recorded keep their text.
- Order and per-SKU CSV exports: column headers follow the language of the
  request.
- Back office: payment provider names come from its language files
  (`method.provider_labels`) instead of French literals.
- OpenAPI schema: the remaining French descriptions of fields, parameters
  and routes, and the docstrings that reach the schema, are in English.
- Nine back-office routes that checked `is_superuser` in their body now take
  the superuser guard: `POST /discount/{discount_id}/use`,
  `GET|POST /group/{group_id}/users`, `DELETE /group/{group_id}/users/{user_id}`,
  the three `GET /group_security/…` reads, `GET /order/status/{order_status_id}`
  and `GET /order-line/product/{product_id}`. A signed-in non-superuser is
  still refused with 403, now with `auth.superuser.required` (with
  `details.user_id`) like every other back-office route, instead of
  `discount.admin_required`, `group.admin_required`,
  `group_security.admin_required` or `order.admin_required`, which are removed
  from the error catalogue (no interface used them).
- API: the routes `BaseRouter` generates (and the routes of its subclasses
  that check the router's policy: products, categories, orders, places,
  shipping routes) refuse a caller their policy does not let in before
  validating the request. An anonymous caller or a customer sending an
  invalid body or parameter now gets the refusal (403
  `resource.authentication_required`, `resource.superuser_required`,
  `auth.role.forbidden`…, unchanged), no longer the 422 of the body. Only a
  body that is not JSON at all is still refused first (422).
- Back end: the policy check moves from the endpoint bodies
  (`BaseRouter._check_auth`, removed) into a dependency,
  `BaseRouter.caller(action)`, giving the route its caller once let in.
- Backend error monitoring: `sentry-sdk` 3.1 (was 2.75), without the
  `fastapi` extra, which 3.x drops (the FastAPI, Starlette, SQLAlchemy, Redis,
  ARQ, httpx2, aiohttp, boto3 and Anthropic integrations still enable
  themselves). 3.x removes `send_default_pii` and `include_local_variables`
  and collects personal data by default; the backend now turns each category
  off through `data_collection`: no user or IP, no cookies, no incoming or
  outgoing HTTP body (3.x newly records the bodies of outgoing calls), no AI
  prompt or answer, no SQL or Redis parameters, no job arguments, no local
  variables; the client-address headers and query parameters stay filtered.
  The standard logging integration, no longer on by default, is listed so a
  record logged at ERROR still becomes an event (INFO and WARNING records stay
  breadcrumbs); 3.x's Sentry Logs are not sent. A test checks what an event
  carries.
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
- Back office: dates are shown in the shop's time zone, no longer the
  browser's, like the rest of the interface, as « DD/MM/YYYY HH:mm » (no
  seconds): abandoned carts, reviews, returns, users, settings, audit log, AI
  drafts and batches, order detail, quote requests, product history. The
  dashboard's date of the day is the shop's day too.
- Back office: amounts follow the shared conventions (« 12 500 F »,
  « 96,20 € »): invoices, credit notes and abandoned carts no longer show
  « 12 500 XPF » / « 96,20 EUR », variants no longer « 1 234,5 XPF »,
  promotions and coupons no longer the bare number with the currency code. A
  missing or unreadable amount shows « — ».
- Back office: percentages follow the interface language (« 40 % » in
  French, « 40% » in English): margins, VAT rates, promotions, coupons, the
  dashboard's conversion rate, a departure's margin rate, the product form's
  VAT rates and inherited margin.
- Storefront: the home page preview banner gives its date in the shop's time
  zone (it was fixed to Tahiti), as « DD/MM/YYYY HH:mm ».
- Frontends (internal): one set of formatters in `@app/utils`. The
  formatting context holds the shop's reference currency
  (`configureFormatting({ currency })`, set by both apps from
  `/system/config`); `formatMoney` takes a missing amount (« — ») and a
  missing currency (the reference one, no longer XPF); new `formatNumber`,
  `formatPercent` (a percent value: 40 → « 40 % »), `formatLongDate`
  (« 1 décembre 2026 », formerly the blog's own helper) and an `empty`
  option of `formatDate` / `formatDateTime` (« ∞ » for an open end). The
  back office no longer formats dates, amounts or percentages by itself.
- Frontends (internal): the lint refuses, in scripts and templates,
  `toLocaleDateString`, `toLocaleTimeString`, `new Date(…).toLocaleString`
  and a `toLocaleString` without a locale, and points to the `@app/utils`
  formatters.
- Backend: SQLAlchemy 2.1 (was 2.0), still declared with its `asyncio` extra,
  the only one that brings greenlet from 2.1 on, and capped below 2.2 (the cap
  sqlmodel declares). The storefront search's DISTINCT ON (grouped offers,
  brand name keys) goes through `postgresql.distinct_on`, the form 2.1 keeps;
  the former `select().distinct(<expression>)` is deprecated.
- Back end: one helper finds or creates an order, payment or shipping status,
  `get_or_create_status` (`features/base/status.py`), through each status
  CRUD's own lookup and `create_draft`. It replaces twelve helpers and four
  inline copies (checkout, order journey, back-office shipping, provider
  notifications and webhook pipeline, manual and document payments, counter
  receipts, card authorisation release, customer and admin cancellation,
  superseded payments, return refunds, shipment cancellation, payment
  handlers). The payment and shipping status catalogues move out of
  `features/initial_data.py` into `features/payment/statuses.py` and
  `features/shipping/statuses.py`; the seed and the flows build their rows
  from them, so a flow only names the status (name, or entity and code).
  What changes:
  - the tracking status `pending` created on the fly at checkout is named
    « En attente », like the seeded one and the back office's, no longer
    « Pending » (rows already in a database are not renamed; nothing reads a
    shipping status by its name, its code is the key);
  - the `Cancelled` payment status (given to the payments of a cancelled
    order) is now seeded at every deploy, with the description it was created
    with (« Order cancelled before any payment »);
  - the shipment cancellation (order cancelled, « Annuler l'expédition ») and
    the shipping status seed look up active rows only, like every other status
    lookup: a status an admin switched off is no longer handed out again, an
    active one is created beside it;
  - a payment or shipping status missing from its catalogue is never created
    (every flow names a catalogued one).
- The status tables still have no unique index on their key: two first
  creations of the same status at the same instant can insert it twice. The
  index, with a migration merging the duplicates, is a separate change.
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
- Back end, internal reorganisation of the supplier code; nothing changes for
  the shop, the back office or the API (same OpenAPI, same error codes, same
  job names):
  - the supplier adapters (registry, contract, Ingram Micro, URL feed, CSV /
    Excel reader) and the Icecat client move from `app/services/` to
    `app/features/integrations/` (`suppliers/` and `services/`);
    `app/services/` is gone;
  - the Icecat field mapping and enrichment triggers live in
    `features/integrations/services/icecat_enrichment.py`, the spec
    re-projection trigger next to the projection: the supplier sync and the AI
    writing no longer import the worker's task modules;
  - the request and the worker read a catalog file through one function
    (antivirus, row cap, column mapping, rows to products);
  - four unused supplier-sync methods of the product CRUD are removed.
- Supplier catalogue import: a product the import could not write
  (`sync_errors` of the import response, of `GET /suppliers/{code}/import-file/{id}`
  and of the import's log) is `{sku, code, message, details}` instead of
  `{sku, error}`. An ambiguous match has the new code
  `supplier.sync.ambiguous_match` (details `match_key`, `candidates`), a coded
  error keeps its own, any other failure has no code and its text as
  `message`. Entries recorded before are read as `message` without a code.
- Import dry run: each detailed row (`sample_resolutions`) says why it
  resolves as it does with a stable `reason` (`empty_identity`, `filtered`,
  `category_skipped`, `ambiguous`, `below_threshold`,
  `below_threshold_hidden`, `hidden_by_mapping`, `disabled_by_filter`,
  `draft_by_mapping`) and its values in `reason_details` (`candidates`,
  `min_quantity` / `min_price`); `message` is its English text, French before.
- Supplier health (`GET /suppliers/{code}/health`): a failed probe says why
  with a `code` of the shared catalogue and its `details`
  (`supplier.credentials.not_configured`, `supplier.sync.disabled`,
  `supplier.feed.misconfigured`, the feed error's own code, and the new
  `supplier.health.api_failed` for the Ingram Micro probe with `error`).
- Integration settings: the JSON schema titles and descriptions of
  `Supplier.settings` and the online-file integration's name are English (the
  back office has its own labels and hints); the supplier code's validation
  message and the "no delivery address" purchase-order error are English.
- Shipping: advancing a consolidation answers its counts (`advanced`,
  `total`, `regrouped_into`, `not_grouped`) and delivering one the number
  delivered (`delivered`), next to the English `message`.

### Removed

- Backend image: FastAPI's `standard` extra is no longer installed; the
  backend declares what it uses of it (`uvicorn[standard]`, which the
  entrypoint runs with uvloop and httptools, python-multipart,
  email-validator, jinja2, pydantic-settings). Gone from the image, none of
  them used: `httpx` 0.x and httpcore (the app, Anthropic's SDK and the test
  client use `httpx2`), fastapi-cli with typer and rich, pydantic-extra-types,
  the OpenTelemetry SDK and OTLP exporter with protobuf and requests; 21
  packages in all.

### Fixed

- `GET /admin/invoices`, `GET /invoices/me` and the group lists returned the
  length of the page as `count` instead of the number of matching rows.
- Lists sorted on a non-unique column (date, name) now break ties on the id:
  a row no longer appears on two pages, or on none, between two calls.
- `payment_receipts.created_by_id` and `modify_by_id` had no foreign key to
  `users`: added. The migration validates them when no receipt points to a
  deleted user; otherwise the keys apply to new rows and the migration log
  says how to finish.
- `group_upgrade_requests.status`: the database default (`'PENDING'`) was a
  value the application cannot read back (it stores `'pending'`). Removed: the
  application always writes the status.
- The default instructions of an offline payment method (cheque, bank
  transfer, cash, purchase order) were always in French: they follow the
  language of the request, English included. Instructions typed by the shop
  are unchanged.
- Storefront: when the server gave no known error code, the cart could show
  the server's own text, and a failed "send me a code" showed a French
  sentence whatever the language. Both use the storefront's translations.
- An infected attachment whose file cannot be deleted is logged instead of
  being passed over in silence.
- Code scanning notes: statements without effect, unused or misnamed
  constants, needless lambdas and `del`, a `== None` test, a star import.
- An unknown `order_by` on a generic list answered 500 `internal.server_error`
  (the raw value went to the database); any column of the table was a valid
  sort, `hashed_password` included. It is now 400
  `query.order_by_not_allowed`, and only the router's sortable columns sort.
- `GET /product/`: an unknown `sort` was silently ignored; it is now 400
  `query.order_by_not_allowed`.
- `GET /order/` for a customer counted the orders of the page, not all of
  theirs: `count` is now the number of their orders.
- The count of a generic list no longer sorts the rows it counts.
- Storefront SSR server: the Express types follow the Express it runs
  (`@types/express` 4.17, was 5.0 for Express 4.22). A root
  `pnpm.overrides` entry keeps them there for `@types/compression`, which
  asks for any version, and Dependabot no longer proposes their next major.
  The Dependabot note on Express 5 is corrected: Quasar builds
  `dist/ssr/package.json` from `frontend/src-ssr/package.json`, so a bump
  there does take effect; Express 5 needs the page catch-all route of
  `src-ssr/middlewares/render.ts` to become `{*path}`.
- `frontend/src-ssr/pnpm-lock.yaml` is removed (and ignored): stale, and
  read by nothing, since `frontend/src-ssr` is a package of the root pnpm
  workspace, installed from the root lockfile by the CI and the image.
- `alembic downgrade base` left the four enumerated types of the baseline
  behind, and upgrading again failed on them.
- The outbox loading tests were never collected (`validate_outbox.py`) and
  one of them could not pass: they are `test_outbox_loading.py`.
- Product page: a refused wishlist change or stock alert shows the error in
  the interface language (the catalogue's text), no longer the server's
  English message.
- `GET /wishlist/public` returned the length of the page as `count` instead
  of the number of public wishlists.
- The addresses and wishlists a customer creates (and the default wishlist)
  had no creation date, so they could not be listed in order.
- `GET /wishlist/me` answers the customer's first list (the default one); a
  customer with several lists could get any of them.
- The test against shadowed routes read `app.routes`, which no longer lists
  the API routes since FastAPI 0.162: it checked nothing. It now reads every
  route and found none shadowed.
- Back office: the product form's VAT rates and a departure's margin rate
  showed the raw decimal (« 16.00% », « 40.00 % du CA »).
- Storefront: the star rating's label followed the browser's language, not
  the interface's.
- A status created on the fly was not the seeded one: payment statuses got
  « Auto-created by provider webhook: … », « Auto-created for manual payment
  workflow: … » or « Payment created at checkout… » as description; shipping
  statuses got sequence 0 (the status lists, ordered by sequence, showed them
  first), no colour or icon and « Auto-created status for … »; the lot's
  `cancelled` status had the leg's description. They are now created from the
  catalogue, `created_at` included (the order and shipment cancellation,
  superseded-payment, webhook and refund paths left it empty).
- Supplier catalogue import (uploaded file and online feed): the API no longer
  answers in French. Every refusal has its own error code, English text and
  details, in the shared catalogue (English and French), and the back office
  says why in its own language (empty file, `.xls` format, no header row,
  antivirus, workbook too large, HTTP error of the supplier's server, login
  refused, private address, feed misconfigured…) instead of the generic
  "The file could not be read" / "The supplier's file could not be fetched".
  `supplier.import.unreadable` and `supplier.feed.unreachable` now only cover
  an unreadable workbook and a network failure; the HTTP statuses are
  unchanged and the import errors' details also carry the file name.
- Rejected rows of an import (`row_errors`, in the response and in the
  import's log) carry a code and details next to their English text; the back
  office translates them. Rows recorded before keep their text only.
- A failed background import keeps its error's code and details
  (`error_code`, `error_details` of `GET /suppliers/{code}/import-file/{id}`)
  next to the English `error_message`: the back office shows it in its own
  language.
- Column-mapping problems (`mapping_problems`, `details.problems`), the feed's
  configuration problems and its health message are in English; the "invalid
  mapping" error of `/admin/suppliers` has the catalogue's text instead of the
  list of problems (still in `details.problems`).
- Online feed: an incomplete stored column mapping (required field not
  mapped, unknown field) no longer stops downloading the file to read its
  headers; only the address and the login are checked first.
- Back office: no server text is shown any more in the supplier screens
  (sync errors, dry-run notes, connection test, sync started, integration
  names, setting labels and hints, the invalid-JSON message of a setting,
  which named no field before), in the shipping screens (next leg, lot
  advanced or delivered) and for a refund or a capture of an order: each is
  worded from the back office's own texts, in French or in English. A capture
  pending at PayPal now reads "payment captured", like the others.
- Storefront: the password reset and guest-activation calls no longer return
  the server's text (the pages already used their own).

### Security

- Local file storage: a key always resolves under the storage root, symbolic
  links included.
- Payment webhooks: an unknown provider gets a fixed message; the reason stays
  in the log.
- Logs: the text format writes a message's line breaks as `\n`, like the JSON
  format, so a value cannot forge a log line.
- Passwords: every byte of a password counts. bcrypt reads the first 72 bytes
  only, so two passwords sharing them were the same password; a password is
  now reduced to a keyed digest (HMAC-SHA-256 with the hash's salt) before
  bcrypt. An existing hash still verifies as before and is replaced at the
  account's next successful login: nobody has to reset their password.
- `pnpm audit` no longer ignores GHSA-fc5q-39xc-vjpf (`picomatch`): the
  advisory is gone from npm's advisory data, and both locked versions (2.3.2,
  4.0.7) are the latest of their lines and patched for the `picomatch`
  advisories that remain. The `pnpm.auditConfig` block is removed.
- Development tooling refreshed within its ranges for the advisories
  `pnpm audit` reported (none of them in the production dependencies):
  `cross-spawn` 7.1.2, `minimatch` 11.0.12 (through `typescript-eslint` and
  `@typescript-eslint/*` 8.75.0), `@intlify/shared` and
  `@intlify/message-compiler` 11.4.28, `vitest` and `@vitest/*` 4.1.12.
  `pnpm audit` reports no vulnerability.
- `/suppliers/{supplier_name}/…` routes: the supplier of the path was looked
  up before the caller was checked, so anyone, signed in or not, could ask for
  an unknown code and read the registered supplier codes in the 404. The
  router now checks the superuser first: an anonymous caller gets 401 and a
  customer 403 `auth.superuser.required`, before any database read.

## [1.0.4] - 2026-12-10

### Added

- Mirror categories: a category can appear under a second parent
  (« Composants › SSD interne ») and lead to its main category's page
  (« Stockage › SSD interne »). Back office → Categories → New category →
  « Mirror of… »: the mirror keeps its own title and place, nothing else.
  - The storefront page of the mirror's parent lists the main category's
    products, as do its search, its characteristic filters and the home
    page « category » collections. The mirror's chip leads to the main
    category's page; an old link to the mirror is redirected there, and the
    sitemap lists the main category only.
  - A mirror never holds a product, a supplier rule, a promotion, a
    characteristic scope, a suggestion, a home page tile, a blog article, a
    tax, customs or margin default, nor a subcategory. Discounts and
    inherited defaults keep following the main category's own branch.
  - The supplier sync never files products in a mirror, though it carries
    its main category's name.
  - Refused: a mirror of a mirror, a mirror its parent already shows, and
    any placement, move or merge making a category list itself through a
    mirror. A mirrored category is deleted only once its mirrors are; merging
    it moves its mirrors to the merge target.
- Back office, categories: a category nothing uses can be deleted (« … » menu
  → Delete, `DELETE /admin/categories/{id}`), which frees its name. The
  deletion is refused while products, sub-categories, categories merged into
  it, supplier rules, discounts, scoped characteristics, other categories
  suggesting it, blog articles or home page tiles and « category »
  collections still point to it, and for a merged category.
- Production entry: behind Cloudflare, traffic can now come in by two paths
  kept ready at the same time, direct access (ports 80/443, as before) or a
  Cloudflare tunnel (`cloudflared` → Caddy on `:8080`, a port never
  published, through a dedicated Docker network `tunnel` with a fixed
  subnet). Every site of the Caddyfile answers on both; on the tunnel path
  Caddy believes `CF-Connecting-IP` from the tunnel subnet only, so the login
  throttle, the audit trail and `ADMIN_ALLOWED_IPS` keep seeing the visitor.
  The `cloudflared` container is optional (Compose profile `tunnel`, token in
  `secrets/cloudflared-token`); new variables `TUNNEL_SUBNET`,
  `TUNNEL_CADDY_IP`, `CLOUDFLARED_VERSION`, `COMPOSE_PROFILES`.
- `scripts/deploy/edge.sh status | tunnel | direct`: checks both paths and
  switches the proxied DNS records of the four public names in one Cloudflare
  API transaction, refusing a path that does not answer (unless `--force`).
  Tested offline in CI (`scripts/tests/test_edge_switch.sh`), next to a new
  validation of the production Caddyfile. Guide: `docs/CLOUDFLARE_TUNNEL.md`.
- Media library: AVIF images are accepted (some suppliers publish their
  pictures in it), re-encoded in WebP like the others.
- Media library screen (back office → Content → Media library), also shown
  in the image picker of every form:
  - search in the file name and the alternative texts (every language);
  - filters by use, by upload date and « unused » (used nowhere), and sort
    by date, weight or file name;
  - pages of 60 images with « show more » and the total count (the picker
    used to show only the 120 latest images);
  - a denser grid and a detail panel: file, size, use, where the image is
    used (« used by… »), alternative texts, delete;
  - several images selected and deleted at once: those still in use are
    kept and counted.
- API: `GET /admin/media` takes `q`, `unused`, `since` and `sort` and returns
  `{ data, count }`; `GET /admin/media/{id}/uses` lists where an image is
  used; `POST /admin/media/delete` deletes several images. The refusal to
  delete an image in use carries the structured `uses` beside `usages`.
- Returns and withdrawal, the back office (module « Retours et
  rétractation », still off by default):
  - the returns queue `GET /admin/returns` (one page and the count; filters
    on status and reason, search on the return number, the order number and
    the customer's e-mail or name, sorted by request date by default),
    `GET /admin/returns/count` (returns to decide, parcels to receive) and
    one return `GET /admin/returns/{id}` (lines with the units bought and
    asked for, price, serial numbers, condition and units received;
    customer, order, comment, photos to download, masked bank details,
    withdrawal declaration, timeline and who did what, the team's note, the
    actions open to the signed-in user);
  - the customer service accepts (`POST …/accept`, an optional message) or
    refuses (`POST …/reject`, a reason) a requested return, and closes an
    accepted or received one without a refund (`POST …/close`: an exchange,
    a repair, a goodwill gesture); the preparer receives the parcel of an
    accepted return (`POST …/receive`): per line the units received (a
    partial reception is allowed) and their condition (resellable, damaged,
    defective); the accountant reads the returns (the refund comes later);
    administrators do everything; anyone of them keeps the team's note
    (`PATCH /admin/returns/{id}`, never shown to the customer);
  - on reception, resellable units go back to the sellable stock (restock
    alerts re-armed) and damaged or defective ones to the after-sales place
    « SAV / non vendable », created on first use and never counted as
    sellable; the units go to the product's active stock row; each credit
    is a stock movement with the new reference type `return`;
  - each change locks the return and checks its status again: a wrong
    transition, or a second reception, answers 409 `return.status_invalid`;
    a refused return frees its units for a new request, and so do the units
    of a received return that never came back; a refusal reason of spaces
    alone is refused (422);
  - e-mails to the customer, in the request's language (French and English):
    return accepted (the return number to write on the parcel, the return
    address and instructions of the settings, who pays the shipping: the
    customer for a withdrawal, the shop for a defect or a delivery error),
    refused (the reason), received, closed;
  - « Retours à traiter » counter (`returns_requested`) on the admin
    dashboard;
  - admin « Retours » screen (menu « Ventes », next to the orders, shown
    while the module is on to administrators, the customer service, the
    preparer and the accountant; `/returns/<id>` opens one return, the link
    of the team's e-mail): the list with its filters, search and pages, and
    a menu counter of what waits for the signed-in person (returns to decide
    for the customer service, parcels to receive for the preparer); the
    detail shows the lines, customer, order, comment, photos, masked bank
    details, declaration, timeline and the team's note, with the actions the
    person may take (accept with an optional message, refuse with a reason,
    record the reception line by line with where the units go, close); a
    « Retours » tile on the dashboard and the order's returns on its page;
  - storefront: a return's row shows, once accepted, the number to write on
    the parcel, the return address, the instructions, the team's message and
    who pays the shipping; once refused, the reason; once closed, the note.
- Returns and withdrawal, the customer's request (module « Retours et
  rétractation », still off by default):
  - from « Mes commandes », a customer asks to return units of a delivered
    order for a withdrawal, a defect or a delivery error; the form gets, per
    order line, the units bought, those already in a return that was not
    refused, what is left and the refusal for each reason, plus the
    withdrawal deadline (`GET /orders/me/{id}/returns/eligibility`,
    `POST /orders/me/{id}/returns`);
  - each request gets a number `RET-YYYY-NNNNN` and is followed from the
    account (`GET /returns/me`, `GET /returns/me/{id}`); two requests can
    never ask for more units than were bought (the order row is locked);
  - an order paid by transfer, cheque or cash asks for the IBAN and the
    account holder: checked (mod-97 key), stored encrypted, only ever shown
    masked;
  - a withdrawal keeps the declaration as the customer made it (text,
    version, date);
  - a defect or a delivery error takes up to five photos or PDFs, checked
    like the messaging files (antivirus, metadata removed, HEIC converted);
  - e-mails « return request received » to the customer (French and
    English) and to the customer service team;
  - the order line id in the lines of « Mes commandes » and `can_return` on
    the order detail;
  - the account export includes the returns; deleting the account keeps them
    for the books without the bank details, the comment, the photos and the
    name signing a withdrawal declaration (the declaration, its date and
    version stay);
  - storefront: « Retourner un article » on the order page opens the form
    (reason with the reason it is closed when it is, the withdrawal deadline,
    quantities bounded per line with the line's refusal explained, comment,
    photos for a defect or a delivery error, IBAN and holder when needed,
    the withdrawal declaration to confirm, who pays the return shipping),
    then shows the `RET-…` number; a refused photo can be sent again from
    that confirmation, and a refusal on stale quantities reloads them; the order page
    lists its returns and the
    account has a « Retours » tab with each request's status.
- Returns and withdrawal, foundations (module « Retours et rétractation »,
  off by default):
  - the order keeps its delivery date (`delivered_at`, set when it moves to
    « Delivered », cleared if it goes back on its way), the start of the
    withdrawal period; orders already delivered take their last change date;
  - the order keeps whether a consumer or a professional bought it
    (`customer_kind`, frozen at checkout: professional with a business
    registration number on the invoice or in a validated price group);
  - a « Returnable » switch on the product form (on by default): off, the
    product page says the article is excluded from the right of withdrawal;
  - settings: withdrawal period (14 days by default), return address and
    return instructions;
  - one eligibility rule for every screen: withdrawal for consumers within
    the period on a returnable article, a defect while under warranty, a
    delivery error at any time; services and gift cards are never returned.
- Returns (lot 4): the refund of a received return, by the accountant (role
  « Comptable ») or a superuser. `GET /admin/returns/{id}/refund-proposal`
  computes it server side: per line the invoiced net of the order line
  (promo-code and configuration discounts included) prorated on the units
  received, cumulatively over the order's returns so that a line fully back
  credits exactly its net; the outbound shipping, payment and deposit fees,
  once per order, given back by default for a withdrawal of the whole order
  (the accountant may include or leave them out); what the payments can still
  give back and how the refund would be spread; the error codes that would
  stop it. `POST /admin/returns/{id}/refund` takes a deduction per line
  (« décote », with its reason) and, for a defect or a delivery error, the
  customer's return postage reimbursed.
- The refund is spread over the order's payments: card and PayPal first
  (newest first), then the payments by transfer, cheque, cash or purchase
  order, then the store credit (credited back to the wallet, with a refund
  record and a credit note — a store-credit payment used to be refundable
  only by a manual grant, without any document). A payment by transfer,
  cheque or cash is refunded by a transfer the team makes to the IBAN the
  customer gave: the refund waits « pending », the accountant reads the IBAN
  (`GET /admin/returns/{id}/iban`, each reading audited) and confirms the
  transfer (`POST …/refunds/confirm-transfer`); the bank details are erased
  once the return is refunded.
- New return status `refund_pending` (money on its way: a transfer to make,
  a provider refund to confirm — `POST …/refunds/confirm` —, a failed refund
  to retry — `POST …/refunds/retry`, which refunds only the outstanding
  amount, to the order's payments again or, with `method: store_credit`, to
  the customer's wallet when a card or a PayPal account can no longer be
  refunded). A pending refund that never happened (checked at the provider
  or the bank) is marked failed with `POST …/refunds/{refund_id}/mark-failed`
  (`return.refund.not_pending` otherwise), then retried. A provider refund
  confirmed from the order page moves the return on too; a return's transfer
  is confirmed only from the return.
- One credit note per return: its lines (units, net unit price, amount,
  deduction, net, tax rate), the fees on their own line, the tax per line
  rate. The credit note PDF lists the returned articles. The customer gets
  one « Retour remboursé » e-mail with the amounts, instead of one e-mail per
  refund.
- The return's refund amounts on the admin detail (refunds, credit note, who
  asked and finished the refund), on the customer's return (`refund_state`,
  amounts, `credit_note_id`), and the `received` / `refund_pending` queues in
  `/admin/returns/count`.
- Back office, « Retours » page: a « Rembourser » action on a received
  return for the accountant and the administrator. The dialog shows the
  proposal (lines with their amount and VAT rate, a deduction per line with
  its required reason, the fees, the return postage for a defect or a wrong
  article), the total and its spread over the payments, recomputed as the
  accountant types (the proposal now also gives every payment the refund can
  draw on, `sources`, and `balance_given_up`); a notice says that a transfer
  is made outside the site and confirmed afterwards. A refund under way
  offers « Confirmer le virement » (the IBAN is shown in clear only after
  « Afficher l'IBAN »), « Confirmer le remboursement » and « Relancer le
  remboursement ». The detail shows the refund amounts, the refund
  operations, the refund steps in the timeline and a link to the credit note
  PDF. The « Retours » menu counter counts the returns to refund for the
  accountant. Errors and blockers are translated from their codes.
- Storefront: the customer's returns show the refund under way or done with
  its amount (and the deduction with its reason), and a link to the return's
  credit note.
- Operator alerts `returns.refund_failed` and `returns.credit_note_failed`;
  16 new API error codes (`return.refund.*`, `return.iban_unavailable`,
  `order.balance_cancelled`).
- Back office, product variants: the variant's image can be picked from the
  media library or dropped on the field (uploaded on the spot), with a
  thumbnail; a pasted URL still works.
- Variant options referential: back office → Catalogue → Variant options
  lists the options (Colour, Size…) and their allowed values, in display
  order, with their translations and, for a colour option, a swatch per
  value.
  - The migration fills it from the existing variants and unifies their
    spellings (« couleur = noir » and « Couleur = Noir » become one).
  - Renaming an option or a value updates the variants that carry it, and
    their name when it was made of their options. Merging folds one
    spelling into another (« Couleurs » into « Couleur »), and the variants
    follow. Invoices, quotes and credit notes keep the text they recorded.
  - An option or a value still used by a variant cannot be deleted: it is
    merged instead.
  - Refused: a merge that would leave two variants of one product with the
    same options, or a variant with two different values for one option.
- A retired variant with no history can be deleted for good (back office →
  product form → Variants, trash button on a retired variant;
  `DELETE /admin/products/{id}/variants/{variant_id}/permanent`). Its cart,
  wishlist, stock-alert, price, supplier-mapping and analytics rows go with
  it. Only a retired variant can go (`product.variant.delete.active`
  otherwise). One that was ordered, quoted, in a supplier order or a
  receipt, has stock or any stock movement (the audited stock history
  stays), belongs to a configuration, has reviews or is targeted by a
  discount is refused (`product.variant.delete.blocked`, the reasons in
  `details.reasons`) and stays retired.
- Back office, product variants: a retired variant can be put back on sale
  (`POST /admin/products/{id}/variants/{variant_id}/reactivate`); refused
  when another active variant carries the same options.
- Back office, variants of an article: a notice lists the variants left on
  another cost currency, tax rate or category than the article (fields the
  variant form does not show) and « Aligner sur l'article » puts them back
  (`POST /admin/products/{id}/variants/realign`). A variant's own pricing
  mode is shown in the list (« Mode propre : … ») and kept by the alignment.
- Back office, variant form: « Supplément sur le prix du parent » is offered
  only on a fixed-price variant of a fixed-price article; a supplement left
  over is cleared when a price is typed instead.

### Changed

- Back office, categories: a new category is created in the full category
  form (name, description, parent, image, VAT, customs, margin) instead of a
  name-only dialog followed by a second, mostly empty one. Only the name is
  required.
- Back office, categories: the form has a single « Name » field, editable at
  any time, in place of a frozen name and a separate « Shop title ». A rename
  is stored as the storefront title; the original name stays what the supplier
  sync matches on and is shown under the field once they differ.
- Back office, categories: the parent, suggested and merge-target pickers
  say they can be searched (« Type to search… »), the suggested categories
  can now be filtered by typing, the list is denser and always
  shows its scrollbar, and entries are sorted naturally
  (« Cat 2 » before « Cat 10 ») with their full path.
- The first deploy carrying this change recreates Caddy (a few seconds) to
  join the `tunnel` network, even without a tunnel: check beforehand that
  `172.31.254.0/29` overlaps no Docker network on the server, or set
  `TUNNEL_SUBNET` and `TUNNEL_CADDY_IP`.
- Before rolling back to, or deploying, a release older than this change
  while the DNS is on the tunnel, switch to direct (`edge.sh direct`): that
  release has no `tunnel` network, no `:8080` listener and no `cloudflared`
  service.
- `GET /admin/media` returns `{ data, count }` instead of a bare list.
- The team's e-mail about a new return request links to the return in the
  back office instead of the order.
- The stock list of the back office (`GET /admin/inventory`) only reads the
  sellable stock row of a product: units on another place (the after-sales
  place) no longer list the product twice.
- Deleting an account also clears the team's note on its returns; the
  account export leaves it out.
- A refund recorded for a return keeps its link (`refunds.return_id`), its
  kind (`provider`, `manual`, `store_credit`) and the idempotency key sent to
  the provider (PayPal's `PayPal-Request-Id` is now the refund's id for the
  returns' refunds). The `payment.refunded` event carries `return_id`; for a
  return's refund the per-refund credit note, the per-refund customer e-mail
  and the gift-card « partial refund » alert are skipped.
- A deposit order whose balance is unpaid can be refunded only when the whole
  order comes back: the deposit goes back, the balance is given up
  (`orders.balance_cancelled_at`), its waiting payments are cancelled and it
  is never asked again (`order.balance_cancelled` on a manual request). A
  partial return of such an order is refused (`return.refund.balance_unpaid`).
  When the order comes back over several returns, each one gives back its
  share of the deposit (`balance_share_ratio` on the proposal: what was
  collected over the order total) and the last one what is left, so that
  each return's deduction is taken on its own goods. The balance is not
  given up while instalments were already received on it
  (`return.refund.balance_receipts`).
- An order with an authorised, not captured payment is refused
  (`return.refund.payment_not_captured`): capture it first.
- New invoices carry `order_line_id` and `product_id` on each line (older
  invoices are matched by description, quantity and price). The return
  postage reimbursed is refunded with the money but stays off the credit
  note: the refunds of a return may exceed its credit note by that amount. It
  is drawn on the order's payments while they hold enough; the part they
  can no longer give back (an order coming back whole) is credited to the
  customer's wallet (`return_requests.postage_wallet_amount`, no payment
  refund).
- A provider call that breaks without a clear refusal (a PayZen gateway
  that does not answer, an unreadable answer, a PayPal timeout after the
  request was sent) no longer rolls back the refunds already made in the
  same operation: the refund stays « pending », to check at the provider,
  then confirmed or marked failed — never retried blindly, which could
  refund twice. A PayZen « ERROR » answer is a plain failure.
- The credit note of a return names the articles as the invoice did (a
  product renamed since keeps its invoiced name and reference).
- Reading a customer's IBAN writes its audit line first, in the same
  transaction: no audit line, no IBAN. « Afficher l'IBAN » is offered only
  when the return holds one (not for a purchase order).
- The refund of a return to the wallet is labelled in the customer's
  language in the wallet history.
- Downgrading the lot 4 migration is refused while a return has a refund
  under way (`refund_pending`): settle it first.
- A refused return, or one closed without a refund, forgets the customer's
  IBAN at once (`iban_erased_at`): no transfer will be made with it.
- Back office, return detail: the unit price shown is the net one the
  customer paid (the line's discount spread over its units), with the price
  before discount below it; the credit note's link appears by itself once the
  note is issued, without reopening the return; only the accountant and the
  administrator get the PDF link (the others see the note's number); the
  browser's Back button closes an open return; the wallet is labelled
  « Porte-monnaie » (no longer « Avoir », the credit note's word); the card
  refund confirmation says to make the refund in the provider's back office
  when it was not sent automatically.
- Storefront: the refunded return postage is shown apart (it is not on the
  credit note), and the order page opened directly — the « Retour
  remboursé » e-mail's link — shows its returns once the shop configuration
  is read.
- The variant form picks the option and the value from lists drawn from the
  referential; one it lacks is added to it with Enter. A variant takes the
  referential's spelling and order, and options outside it are refused
  (also on API product creation and update).
- The product page's variant selector shows the option and value labels in
  the visitor's language, in the referential's order, with colour swatches.
- Back office, product variants: under a product whose price is computed
  (local or import mode) the variant's sale price is shown read-only as
  computed and the cost is marked required, instead of a free price field
  whose value was ignored.
- Back office, product form: a warning says that an article in a computed
  pricing mode without a purchase cost has no price and shows « on quote ».
- Back office: a variant has one form. Opening a variant from the products
  list now opens its article on its variants, with that variant's form on top,
  instead of the full product form — where a variant could be left on another
  pricing mode than its article without anything showing it. The variant form
  now carries the pricing mode (the article's by default, said when it
  differs); « Fiche complète » still reaches the fields it does not carry
  (gallery, descriptions, promotion).

### Fixed

- Back office: the short confirmations of the AI help (text accepted,
  translation queued, proposal rejected, batch sent…) and of the dashboard
  never appeared: the Quasar Notify plugin was not loaded. A test now checks
  that every Quasar plugin the code calls is loaded.
- Storefront catalogue: the category shown, when it has sub-categories, was
  drawn as a « back » chip (‹ Réseau) that led to the same page. It is now
  shown selected; only its parents keep the ‹ that goes back up.
- Production: uploads to the media library regularly ended as a `502` (shown
  as a CORS error by the browser). Each API container ran 4 Uvicorn workers of
  about 230 MB in a 1 GB limit, and encoding one image added up to 460 MB, so
  the kernel killed a worker — with every request it was serving. Now:
  - the image is decoded once: a JPEG straight at the largest size produced
    (1/2, 1/4 or 1/8), rotated in place, each width made from the previous
    one — the peak for a 40-megapixel JPEG drops from 458 MB to about 30 MB
    (80 MB when rotated), 506 MB to 350 MB for a PNG;
  - one image is encoded at a time per worker;
  - the production compose file runs 2 workers per replica (`API_WORKERS`,
    2 replicas, 1 CPU each) and gives each replica 1.5 GB.
- Proxy and API agree on idle connections: Uvicorn closed them after 5 s
  while Caddy kept them pooled for 2 min, a window in which a request with a
  body could be sent on a closed connection and not replayed. Uvicorn now
  keeps them 75 s (`KEEP_ALIVE_TIMEOUT`) and Caddy 30 s.
- Storefront: the site icon chosen in the back-office is now usable by search
  engines. It is derived in 48 and 96 px too (Google shows a favicon only in a
  multiple of 48 px; only 16 and 32 px were declared), the storefront links the
  48, 96 and 192 px sizes, and it serves them from its own origin
  (`/branding/{id}/icon-{size}.png`, relayed from the API) instead of the API's
  host. `/favicon.ico`, the address crawlers and old browsers try first, now
  gives the chosen icon (48 px PNG) instead of the bundled one, which stays the
  fallback while no icon is chosen or the API cannot be reached.
- Media library: phone photos carrying extra frames (depth map, preview —
  Pillow format « MPO ») were refused as « format not accepted »; their first
  frame, the photo, is now used.
- Media library: the heights of the widths produced are computed from the
  original size, without a pixel of drift.
- An image used only in a product's long description, in a homepage text
  section (any language) or as the shop's logo or icon counted as used
  nowhere: it could be deleted and leave a broken image. These places now
  count as uses.
- Outbox: the one-shot poller (`--mode once`, or `--max-events`) delivered
  only the first event of a batch and then failed on the next one; it now
  delivers the whole batch. The continuous service, which takes one event at
  a time, was not affected.
- Back office: a team member refused because of their role now gets
  `auth.role.forbidden` ("Your role does not give access to this action.")
  instead of `auth.superuser.required` ("Administrator access required."),
  which the superuser-only routes and anyone outside the team still get.
- Back office: every role that reads orders may list the grouped departures
  (the orders screen filters on them); customer service got a 403 when
  opening the orders. The costs stay hidden from everyone but administrators.
- Back office, margin preview: a fixed price without a purchase cost showed
  neither the tax nor the price excluding tax; both depend on the price alone
  and are now shown (the margin stays unknown).
- Variants follow their article: a variant copied the article's pricing mode,
  cost currency, tax rate, category and descriptive fields once, when it was
  created, so an article switched to « Prix TTC fixé » afterwards left its
  variants on « Local » — their typed price ignored, « Sur devis » without a
  cost — and on the previous category's characteristics. Changing one of these
  fields on the article now carries it to the variants that still had the
  article's previous value (a variant given its own value keeps it, retired
  variants follow too — as they do a switch to a service or a new article
  price) and reprices them.
- A variant brought from a computed price to a fixed one (following its
  article, or its pricing mode changed in its form) keeps the price it was
  sold at — its last computed price — instead of the article's price copied
  when it was created, or 0 (« Sur devis »). With a supplement under a fixed
  article with a price, it is article + supplement again. A price typed on a
  variant under a computed mode before that field was locked (11/2026)
  cannot be told from the article's copy: it gives way too.
- Back office, product form: the « no cost, shown on quote » warning no
  longer shows on an article sold through its variants (its price is its
  cheapest variant's).

## [1.0.3] - 2026-12-08

### Added

- AI evaluation set: cases with the shop's instructions (an OS list given in
  them, an Icecat text opening on a company blurb, instructions asking for a
  price) and per-case expectations in `scripts/ai_eval.py`.
- Admin brands: each brand tells whether the homepage brand strip shows it
  (to every visitor, or only on a strip restricted to some visitors:
  language, signed-in customers, price groups), or the first reason it does
  not (no page address, no product on the storefront, not chosen, beyond the
  strip's number of brands; to validate and hidden keep their own badge),
  next to how many of its products the storefront shows. When no brand strip
  is published, one notice says so for the whole page. The server computes
  it with the strip's own rule (`strip_status`, `strip_eligibility`,
  `storefront_product_count` on the admin brand listing).
- Admin homepage: the brand strip explains the selected mode, and a brand
  chosen by hand that the strip will leave out is flagged with the reason
  given by the server, or as beyond the strip's number of brands.
- Shipping: a parcel of a cancelled or fully refunded order that was kept
  because it was already with a carrier (shipped, or in a shipped lot) can now
  be cancelled by hand once recovered or stopped: « Annuler l'expédition » on
  « Expéditions » (on the leg, in the lot's menu and in the journey) and on the
  order's « Transport » section, with a confirmation and an optional reason
  (`POST /admin/shipping/trackings/{id}/cancel`). The leg moves to « cancelled »
  and leaves its lot (a lot left without a parcel is cancelled), and its history
  records who did it (`cancelled_by_hand`). Refused for an order still running
  (`shipping.tracking.order_active`, 409) and for a delivered or finished leg
  (`shipping.tracking.finished`, 409); an already cancelled leg is a no-op. The
  customer is not e-mailed (the order's own e-mail told them).
- Shipping: « Expéditions » flags the legs of a cancelled or refunded order
  (« Commande : Annulée ») and the lots carrying such parcels.
- Settings « Boutique physique et référencement local » (Admin → Paramètres):
  street, postal code, town, island or region, coordinates, opening hours
  (one line per group of days, validated; « Lundi au vendredi : 8h - 17h »
  is read too, a closing at 24:00 is published as 23:59), areas served, in-store pickup,
  schema.org store type and Google Business Profile URL; all empty by
  default. `GET /system/config` exposes them, with the legal contact phone,
  as `shop_identity` (unset parts null or empty).
- Storefront: the homepage's JSON-LD describes the shop as a `Store` (or the
  chosen subtype) with its address, position, phone, opening hours, area
  served and `sameAs` (social pages and Google Business Profile) once a
  street or town is set, an `Organization` before; product offers name it as
  their `seller`.
- Storefront: every page carries `og:site_name`, `og:locale` (language and
  shop country) and `og:locale:alternate`.
- Storefront footer: the shop's address and a local line (delivery areas,
  pickup town, phone), each part shown only when set; the address only once
  a street or town is set.
- Prices: computed prices (import and domestic modes) can be rounded to a
  round figure — settings `pricing_rounding_step` (0, 10, 50, 100, 500 or
  1000 in the reference currency; 0 = off) and
  `pricing_rounding_mode` (`up`, never below the computed price, default; or
  `nearest`). On by default: up to a multiple of 100, so after the upgrade the
  nightly re-pricing (or any change to these settings) rounds the computed
  prices of the catalogue. The rounding applies to the tax-inclusive price after the
  payment commission (163 754 → 163 800 F with step 100); the price excl. tax
  is derived from it as before. The step used is capped at 1 % of the price,
  so cheap items are rounded with a smaller step or not at all. Fixed prices
  typed by the admin are never rounded; group discounts and promotions apply
  on the rounded price. A change re-prices the catalogue. The product form's
  margin panel shows the computed price before rounding when it differs.
- Storefront footer: the shop's main categories (first level, with products
  on sale, up to 8) as links to their catalogue pages, on every page and in
  the server render (`GET /category/sitemap` tells which have products; the
  server render keeps that list five minutes rather than asking on every page
  view).
- Sitemap: the catalogue's category pages (`/catalogue?cat=<id>`), for the
  categories the storefront offers that hold at least one product on sale
  (`GET /category/sitemap`, with the date of their latest change).
- Storefront in English for search engines: `?lang=en` gives a page's English
  address (the parameter wins over the cookie and `Accept-Language`, for that
  page only, and links followed from that page keep it). Indexable pages
  carry `hreflang` alternates (`fr`, `en`, `x-default`) and the canonical link
  of the language their address names (the plain address stays the French
  page whatever a cookie shows; a language the shop does not offer falls back
  to the plain address); their JSON-LD addresses follow it too. The sitemap
  lists every page in each offered language with its `xhtml:link` alternates
  (only the default language, and rebuilt after 5 minutes, when the API
  fails to give the languages, products or categories).
- `GET /product/sitemap` gives each product's slug; the sitemap uses it.

### Changed

- Back office: a record's name now opens its edit dialog, as on the products
  list, wherever the row has an edit button: brands, canned replies,
  carriers, customs rates (the category), delivery modes, discounts (the
  code), homepage blocks, packs, content pages, payment methods (« Éligibilité
  des paiements »), promotions, spec definitions (the label) and tax rates
  (the code, or the name of a coupon without code). On « Départs groupés »,
  a social reminder's date opens it while it is not sent. The name is a real button (keyboard focus, Enter / Space), the
  edit buttons stay, and categories, suppliers, users, logistics routes,
  grouped departures and products, which already did it, are unchanged. The
  blog list's title uses the same link. A long name wraps in lists and
  cards; in tables it stays on one line and is cut with an ellipsis, the
  full name in the tooltip.
- Back office: on « Commandes fournisseur », the customer order number opens
  the order.
- Back office: a test fails when a list with an edit button does not make
  the record's name open the same action.
- AI writing: the shop's instructions for a draft (« Consignes ») are now
  followed. The model reads them as the shop's own guidance, placed last before
  the ask, and they take precedence over the default outline, tone and
  emphasis (the maximum length of each field stays). What they state about the product (a list of compatible operating
  systems, a use, a warranty) counts as a fact: the model may cite it (`C1`),
  the checker no longer blocks a compatibility or a number that comes from
  them, nor warns about a warranty or after-sales service they give on a brand
  page, and a « missing information » note the facts typed for the request or
  an instruction giving a value (« OS : Windows 11 », « garantie 2 ans »)
  already answer is dropped; an instruction that only names a topic
  (« parlez de l'autonomie ») keeps the note. Prices, stock, delivery and
  contact details stay forbidden.
- AI writing: product, brand, « Notre sélection » and the shop's other texts
  are written for the customer reading the online store: persuasive, every
  benefit backed by a fact, about the product rather than the manufacturer
  (Icecat company blurbs and brand history stay out), with notes for the shop
  kept in « Informations manquantes », never in the texts. Prompts reworded
  without capitals or « DATA » warnings on the shop's own input; supplier,
  Icecat and website texts are still treated as data. Prompt versions bumped.
- AI review: « Régénérer » starts from the instructions and the facts the
  draft was written with (they were silently dropped), and offers a « Faits à
  ajouter » box next to the missing information; the AI journal keeps the
  facts too. The instructions field says what it does.
- AI image help: the instructions typed in the Images tab are followed too
  (angle, wording, what they state about the subject), while the images and
  the texts in them stay data. Prompt version bumped.
- Product search: `with_facets` (default true) lets a page that shows no
  filter skip the facets; the brand page sends false (four aggregate queries
  fewer).
- Storefront search, suggestions and brand page run with autoflush off: a
  change left on a loaded row is never written by a read, and is logged.
- Storefront server render: the shop configuration and the announcement are
  read in parallel.
- Cart: a line no longer keeps the price of the day it was added until the
  checkout refuses it. Reading the cart (`GET /cart/me`, `GET /cart/guest`)
  prices each line again with the checkout's rule (customer price group,
  line import mode), updates the lines that moved in one short conditional
  write and lists them once in the new `price_changes` field of the cart
  (`product_id`, `product_name`, `previous_unit_price`,
  `current_unit_price`); the cart mirrors (`PUT /cart/items`,
  `PUT /cart/guest/items`) report a move on a line kept on the same mode,
  and the sign-in merge (`POST /cart/merge`) a move on a line of the
  account's cart. The read never waits on a lock: a cart the checkout
  holds, or a line another request is writing, is left for a later read
  (no deadlock with the checkout); a line that cannot be priced right now
  keeps its price instead of failing the read.
  Lines of an issued quote keep their quoted price, articles on quote and
  articles no longer for sale are left as they were; the checkout still
  refuses a price that moves after the read (`cart.price.changed`).
- Storefront: on a visit (and at most once a minute) the cart checks its
  prices against the server, adopts the new ones, browser copy included,
  for an account and a visitor alike, and the cart page, the cart drawer and
  the checkout page show which prices went down or up, from what to what,
  until the customer closes the notice (a move too small to show in the
  display currency is left out). The checkout page waits for that check
  before computing its quote. The answers of the cart mirror and of the
  sign-in merge update the prices the same way; the customer's own price
  applied at sign-in (group price, quoted price) is not called a move.
- Fallback titles and descriptions name the place the shop serves (the
  island or region typed in the back-office, else the shop's country in the
  page's language, so the country's name appears even before any local
  setting is filled) instead of a place written in the texts: home, category,
  brand, brand index, configuration and product pages; without a place they
  read without one. The home title becomes « {shop} – Computer equipment … »
  and a product without a description gets a description naming it.
- Product JSON-LD: the manufacturer part number is the `mpn` (no longer the
  `sku`: the shop keeps no reference of its own) and the barcode a `gtin`
  only when it is a valid GTIN-8/12/13/14 (no longer always `gtin13`).
- Admin: the legal contact phone's label asks for the international format
  (country code first), the form search engines and `tel:` links need.
- Catalogue: the category chips are links to each category's page
  (`/catalogue?cat=<id>`, `?lang=en` kept on an English page) that search
  engines can follow; a plain click still filters in place, a ctrl- or
  middle-click opens the page in a new tab.
- Catalogue pagination: each page is a link rendered by the server (filters
  and language kept, no `page` parameter for the first page).
- Product breadcrumb: the catalogue and category links carry the page's
  language (`?lang=en`), in the category page's canonical form.
- Internal search results (`/catalogue?q=…`) are `noindex, follow`, without
  canonical or `hreflang` links.
- A category page is its own canonical (`/catalogue?cat=<id>`, without the
  other filters), no longer `/catalogue`, and carries the category's name in
  its title and its description (else a generic one naming it).
- A product keeps the slug of its source-language name in every language
  (`ProductPublic.slug`): the English page no longer moves to a slug of the
  English name.
- Switching language on a `?lang=` address drops the parameter; filtering the
  catalogue keeps it. Rendered pages answer `Vary: Accept-Language, Cookie`.

### Fixed

- Storefront: brand pages (`/marque/<slug>`) and the catalogue search no
  longer take several seconds at random. PostgreSQL's JIT, which compiled the
  search's count, page and facet queries again on every visit (5.5 s against
  26 ms for a brand of 10,000 products), is switched off for the
  application's connections (`docs/DEPLOYMENT.md`).
- Storefront: showing a product's price no longer writes to the product.
  The search, the brand page's selection, the homepage, packs and the other
  storefront lists set the displayed price as an in-memory value: an
  `UPDATE products` was flushed for every product shown and its row lock held
  until the request ended, queuing other visitors, the price refresh, the
  supplier sync and the checkout behind it.
- Catalogue search: a product without a cached price is priced in memory for
  the page and left to the pricing task, instead of being written through a
  second database connection on every view. Until that task runs (on a
  price-affecting write, or nightly), such a product shows its price but is
  left out of the price filter and sort, which read the cached price.
- Back office: editing a product starts from its stored reference price, not
  from the sale price shown by the storefront pricing. A new reference equal
  to the shown price is now stored (it was compared with the shown price and
  silently left out of the update), and the cached price is computed from
  the reference.
- Homepage brand strip, brands chosen by hand: a brand with no product the
  storefront shows is left out, as in automatic mode, the brand index and the
  sitemap (its page was empty).
- Orders: cancelling an order (from the back office or by the customer) now
  cancels its shipments that have not left. Their legs move to the new
  « cancelled » shipping status and leave their lot, a lot left empty is
  cancelled too, and each leg's history records it. They drop out of
  « Expéditions » (shown again under « Afficher les terminés ») and can no
  longer be shipped, delivered, advanced or added to a lot. A parcel already
  with a carrier is kept as it is, and the operator is alerted
  (`shipping.cancelled_order_in_transit`) to recover or stop it. Advancing
  such a parcel no longer reopens the next leg, which was cancelled. A
  migration does the same for the orders cancelled before this fix.
- Orders: a customer can no longer cancel an order from their account once
  one of its parcels has left (reason `shipped`).
- Orders: a full refund of an order that has not shipped does the same as a
  cancellation: its legs that have not left are cancelled and leave their
  lot, and a parcel already with a carrier is kept and the operator alerted
  (`shipping.refunded_order_in_transit`). Delivered legs stay (a refund after
  delivery is a return).
- Grouped departures: a cancelled or fully refunded order leaves its
  departure while it is draft or open, and is no longer counted in a
  departure's orders and total, nor reported as one of its unpaid orders at
  close.
- Shipping: a lot cancelled with its orders can no longer be shipped,
  delivered, advanced or filled (`shipping.consolidation.cancelled`, 409);
  « Ship all » / « Deliver all » skip a leg cancelled with its order while
  the lot is processed instead of failing halfway; advancing a leg reads it
  row-locked, so a cancellation committed meanwhile is never overwritten
  with « completed »; a customer cancellation re-checks the parcels under
  lock, so one shipped meanwhile keeps the order; terminal legs can no longer
  be selected to create a lot.

## [1.0.2] - 2026-12-08

### Added

- Release from the GitHub interface, with no command on a workstation
  (DEPLOYMENT.md §8.1): *Actions → « Préparer une version »*
  (`.github/workflows/prepare-release.yml`) takes a version (`X.Y.Z`,
  `patch`, `minor` or `major`; empty = next patch), checks it is above the
  latest release and not tagged yet, folds `changelog.d/` into
  `CHANGELOG.md` on a branch `release/vX.Y.Z`, starts the CI on it and opens
  the pull request « Version X.Y.Z » (or, when the repository does not let
  Actions open pull requests, gives the link to open it by hand).
- `.github/workflows/tag-release.yml`: when a merge on `main` brings a
  `## [X.Y.Z]` section whose tag is missing, it tags the merge commit
  `vX.Y.Z` and starts `release.yml` on that tag. An existing tag is never
  moved; a tag created by hand keeps working as before.
- CI: on a `release/v*` pull request, the « Périmètre des changements » job
  fails when `changelog.d/` still holds fragments (brought in by *Update
  branch*), since they would not be folded into that version.
- `scripts/release/changelog.py latest`, `next [patch|minor|major|X.Y.Z]`
  and `notes X.Y.Z`.
- Release: `release.yml` (and `deploy.yml`) refuse to build when
  `VITE_API_URL` is not `https://api.<domain>`, the only origin Caddy serves
  the API on, or does not match `VITE_PUBLIC_SITE_URL`
  (`scripts/release/check-vite-urls.py`); a missing `VITE_PUBLIC_SITE_URL`
  is a warning, and a `www.` storefront origin is refused (Caddy redirects
  it to the bare domain). v1.0.1 was built with the storefront origin as the API's and
  took the shop down once deployed.
- The frontend images carry the origins they were built with as labels
  (`solutions.natimai.vite-api-url`, `solutions.natimai.vite-public-site-url`
  on the storefront), set by their Dockerfiles.
- `scripts/deploy/deploy.sh` compares that label with `VITE_API_URL` in the
  server's `.env` before the dump, the migrations and the switch, and stops
  with both values when they differ. After the API health check it also
  checks that the storefront and the admin answer on their public URLs
  (`DOMAIN` from `.env`) and that the storefront's scripts call the `.env`'s
  API origin; otherwise it rolls back like a failed API health check.

### Changed

- Background jobs: the services that queue a job (e-mails, `tasks.enqueue`, AI writing) get their Redis pool from `app.core.arq_pool` instead of `app.core.arq_worker`. The worker imports every task module to register it, so importing it from a service closed one import cycle through all the tasks, and CodeQL flagged every new task. A test keeps `arq_worker` out of the services.
- `release.yml` can also be started by hand (or by `tag-release.yml`) on a
  tag reference, never on a branch; the signature identity stays
  `release.yml@refs/tags/vX.Y.Z`. The GitHub release it creates takes the
  version's `CHANGELOG.md` section as its notes (generated notes when the
  tag has none).
- `scripts/deploy/deploy.sh` shows the previous version as its tag
  (`v1.0.1`, it printed `1.0.1`) and says « même version, redéployée » when
  the running version is deployed again; its rollback message names the
  previous version the same way.
- `scripts/release/changelog.py release` also moves the `[Unreleased]`
  compare link to the new tag and adds the version's own link.

### Fixed

- Outbox health checker: the container never started. Its compose command
  (`python -m app.outbox.health_scheduler`) was handed to the image's
  entrypoint, which rejected it (« Unknown command: python ») and exited;
  the container crash-looped, Docker reported it unhealthy while it
  restarted, and the autoheal restarted it again every 5 minutes. The
  command now goes through the entrypoint's `run` (unprivileged user), in
  `docker-compose.prod.yml` and `docker-compose.health.yml`; a test checks
  that every backend service's compose command is one the entrypoint knows.
- Outbox health checker: the container's healthcheck only tells whether the
  scheduler loop is alive: a heartbeat file written after every cycle,
  read by a standard-library script (`app/outbox/heartbeat.py`) instead of
  re-running the whole outbox check, with the application imported, under
  the container's 0.2 CPU / 256 MB. An unwell outbox (Redis or database
  down) is still posted to `ALERT_WEBHOOK_URL` on every status change;
  restarting the container would not fix it.
- Outbox health check: it no longer always answers « error ». It read an
  attribute arq's Redis client no longer has, and read queued jobs as
  hashes when arq stores strings; it now finds outbox jobs by key name, and
  closes its Redis connection after each run (it leaked one every 5
  minutes).
- Outbox health check: an event the poller has just marked RUNNING (being
  enqueued) is no longer put back to PENDING as a « missing job », which
  would have delivered it twice; only events RUNNING for longer than the
  poller's own stale window are, counted as an attempt and abandoned past
  the maximum like the poller does. A queued job retried long after its
  event is no longer reported as orphaned.

## [1.0.1] - 2026-12-05

### Added

- Admin products: a product hidden from the storefront now says why. The
  admin list returns `storefront_blockers` (inactive, not enriched, draft,
  weight missing, customs rate unresolved, fixed price missing, currency rate
  missing, parent hidden); the « Masqué » tag lists them and the product form
  shows them in a notice. The « Vitrine » column and the « Masqués » filter
  read one rule (`storefront_ready_condition`): listed by the catalogue
  (content, publication, price), reached through a listed parent for a
  variant, and priceable (a rate for the cost currency). They used the
  content rule alone.
- Release by tag (DEPLOYMENT.md §8.1): pushing `vX.Y.Z` runs
  `.github/workflows/release.yml`, which checks the CI is green on the
  commit, builds the `api`, `frontend` and `admin` images with the
  `production` environment variables, pushes them to GHCR as `X.Y.Z`, signs
  each digest with cosign (keyless) and creates the GitHub release if it is
  missing.
- `scripts/deploy/deploy.sh vX.Y.Z`, run on the server: checks the tag out,
  pulls the images and verifies their signature (release workflow, this tag,
  this commit), dumps the database, migrates, switches and waits for the
  health check; on failure, Ctrl-C or a dropped SSH session it puts back the
  version the `api` container was running (a GHCR tag, or the images built
  on the server). Going back to an older tag skips the migrations. Requires
  cosign 3. Tested by `scripts/tests/test_deploy.sh`, run with shellcheck by
  a new CI job when `scripts/` changes.
- Brands: an official website (`Brand.website_url`, migration
  `b7e3a9c5d2f4`), normalised to `https://host[/path]` (public host name, no
  IP, port or credentials; error `brand.website_invalid`).
- AI writing of a brand page: when the brand has a website and the setting
  `ai_web_research` is on (default), a first call reads that site only
  (server tools `web_fetch` and `web_search`, restricted to the brand's
  domain, on the model `ai_web_model`) and returns facts with their source
  page. Lines sourced elsewhere are dropped; the rest join the sheet as `W`
  lines, neutralised like any untrusted source, stored on the generation for
  the review and the acceptance, and shown with a link to their page. The
  cost is reserved with the draft and counted in it; a site that cannot be
  read leaves the draft to the catalogue with a `web_unavailable` warning.
  Without a website, the drafting request is unchanged byte for byte.
  The reading has its own time limit (150 s) and stops resuming a paused
  turn once its reservation is spent; what it cost is counted even when it
  is cut short. Its sources are stored as rebuilt from the checked host
  (no user info, backslash or port), and `www.` is kept when dropping it
  would leave a public suffix (`www.co.uk`).
- File storage on Cloudflare R2 (or any S3-compatible store): the S3 client
  now signs with SigV4, uses path-style URLs and sends checksums only when
  required. `python -m app.scripts.migrate_storage_to_s3` copies the local
  storage volume into the bucket under the same keys: it is a dry run by
  default and `--apply` copies. It records each file's content type, checks
  sizes, can be re-run, and reports any file the database references that is
  in neither place. `docs/DEPLOYMENT.md` gives the procedure step by step:
  bucket, token, CORS for the storefront's purchase-order upload, CSP,
  cutover, rclone backups and rollback.
- **AI writing (`ai_writing` module, off by default, needs `ANTHROPIC_API_KEY`)**: Claude drafts texts that a person reviews before anything is published (never published automatically, marked « generated, to review » in the admin). New `/admin/ai` routes and an « AI writing » admin page.
  - Product sheets: name, summary, long description, highlights (`features`), SEO title and description, drafted only from the supplier, Icecat and characteristic data (no invented specification, compatibility or price). Drafts are reviewed field by field, with warnings, conflict detection and locks against supplier and Icecat overwrites. New product columns `seo_title` / `seo_description`, used by the storefront's `<title>` and meta description.
  - Brand sheets (summary, page text, quote) and the « Notre sélection » hooks.
  - Catalogue batches through the Message Batches API (half price), with an estimate, a monthly budget cap, cost tracking, alerts and a usage page.
  - French → English translations of products (including highlights and SEO texts), brands, « Notre sélection » lines and blog articles, as drafts to review; a « Translations » tab lists what is missing or stale.
  - Blog « Conseils » assist for the writer and editor roles (summary, SEO, outline and similar suggestions for an article; never written to the article by itself).
  - AI help in every admin text editor (lot 6): one shared base. On the server, a registry of content types (one adapter per type: allowed facts, fields and limits, prompt, output schema, save through the existing save service, roles) with `GET /admin/ai/content-types` and `POST /admin/ai/preview`. In the admin, one « Proposer un texte (IA) » button and panel with fill and advice modes, review field by field and a translation offer. It covers configurations (packs and their component notes), categories, editable pages, homepage sections and homepage SEO, characteristic labels (translation only), and every rich-text and plain text field (`RichTextEditor`, `AiField`). Products, brands and the blog « Conseils » panel now use it without any change in behaviour.
  - AI help on images (Claude vision; Claude never creates or fetches an image): an alternative text in French and English written from the image itself (a draft that a person accepts), and advice to read: what a product sheet's images lack, a placement plan for a brand page or an article, and a check before publishing. Only media library images are sent, resized server side, and their tokens count in the estimate and the budget. New `media_assets.translations` column (migration `a6d2f8b4c3e1`); the English storefront reads the English alt.
  - New API error codes in both catalogues, including `ai.draft.other_pending` (409).
- Admin media uploads: the browser refuses an image over 40 million pixels
  (the API's `MAX_PIXELS`) before sending it, with a translated message (an
  image whose dimensions cannot be read is left to the server). Images can be
  dropped (or picked « From the computer ») directly on the site logo and icon
  (Branding) and on each featured category of a homepage section.
- Catalogue: the « See the {brand} page » link under a manufacturer filter is
  resolved by the server (`brand_page` in `POST /products/search`) and shown
  in the server render, for any spelling of the brand (name, alias or same
  normalised key: « HP Inc. » → HP). Only a validated, shown brand with
  products on sale is linked; the link of a previous filter never lingers
  while a new search runs or after it fails. The lookup reads listed brands
  and aliases only.
- Blog « Conseils » (`docs/internal/CHANTIER_BLOG.md`, lots 1 to 3, module
  `blog`, off by default even in full mode — `ModuleSpec.full_default`):
  - Articles (`blog_posts`, migration `v3a7c9e2b4d6`): section (guide,
    comparatif, actualite, cas_client), states draft / in review /
    published, scheduled publication, up to 12 cited products with a
    translated label, any number of configurations, optional translations
    (served only with their title, excerpt and body). A published article
    keeps its title, excerpt and cover.
  - Public API `GET /blog/posts`, `/blog/posts/{slug}`, `/blog/sitemap`,
    `/blog/preview/{slug}` (`X-Blog-Preview` token); admin API
    `/admin/blog/posts` with submit, publish (now or scheduled),
    return-to-draft with a comment, unpublish and preview token.
    `GET /packs` accepts `ids`.
  - Team roles « Rédacteur » (`writer`, edits only their own drafts, never
    publishes) and « Responsable éditorial » (`editor`), enforced by the
    server; blog and page images in the media library without delete;
    landing screen « Conseils ». E-mail notifications in the operator's
    language (editors on submission, the author on return to draft and on
    first publication).
  - Admin « Conseils » screen: filtered list (state, section, author,
    translation, review date, « needs attention »), full-screen form (texts
    per language with SEO counters, cited products and configurations,
    cover, brand, category, date, quote block, date to read again),
    actions by role and state, preview and « view on the site », guard on
    unsaved changes; « Unpublish » takes the article offline first, then
    saves pending edits on the draft.
  - Storefront `/conseils` (section filter, pagination, pages from the second
    `noindex`) and `/conseils/<slug>` (cover, text, cited products at the
    visitor's price, configurations, brand and category links, related
    articles, « French only » notice); `BlogPosting` JSON-LD, breadcrumb,
    `og:` article tags; sitemap entries; « Conseils » links in the header,
    mobile menu and footer while the module is on; draft preview from the
    admin link (token in the fragment, banner, never indexed).
  - Quote request from an article (lot 2, context `article`, published
    article with its quote block on): the cited products are attached, the
    shop's e-mail, conversation and messaging name the article (in the
    customer's language for them). Admin « Devis »: « Article » source and
    filter; admin « Conseils »: number of quote requests per article.
  - Lot 3: « Nos conseils sur <marque> » on brand pages, « Guides sur ce
    produit » on product pages, homepage section « Derniers conseils »
    (`latest_articles`), RSS feed `/conseils/rss.xml` (20 latest, cached,
    stops as soon as the module is off), daily views per article
    (`blog_post_view_daily`, migration `w4b8d0f3c5e7`, browser only), daily
    job `check_blog_posts` (hidden cited products, review date passed, stale
    translations; Monday alert `blog.maintenance`, shop time zone).
  - The media library refuses to delete an image used by an article, or by a
    translated content page (translations used to be skipped).
- Storefront brand index `/marques`: every validated brand with products on
  sale, by its logo or its name, with its product count, grouped by initial
  with a letter bar, server-rendered and in `sitemap.xml`; « Marques » link in
  the header, the mobile menu and the footer; the brand page's breadcrumb goes
  through it (`GET /brands/directory`). Catalogue filtered on a brand: a « See
  the {brand} page » link beside the active filters. Admin « Marques »:
  reminder of the brands still to validate, with a shortcut to the filter.
- Brand page quote block: optional title and text per brand, translated
  (« Page » tab of the brand dialog, `brands.quote_title` / `quote_text`,
  migration `x5c9e1a4d6f8`); left empty, a generic text is shown.
- Admin media library: drag and drop of one or several images, a « Choose
  files » button and Ctrl+V; an image dropped on a form's image slot (product
  main image and gallery, brand logo and banner, category, configuration,
  homepage section, article cover) is uploaded and set directly. Type (JPEG,
  PNG, WebP) and size (8 MB) are checked before the upload.
- Product page: picking a variant updates the key-spec tiles and the
  characteristics table (the variant's own values replace the parent's, its
  extra characteristics are added); `GET
  /product/{id}/variants/{variant_id}/specs`, and `GET
  /product/{variant_id}/key-specs` merges a variant with its parent.
- `scripts/release/update.sh`: the manual update on the server (DEPLOYMENT
  §8.2) in one command, POSIX sh (runs under BusyBox `ash`) — fast-forward
  pull with a preview of the commits and new migrations, confirmation
  (`-y` to skip), pre-deploy database dump (5 kept), `build --pull`,
  migrations, `up -d`, health check on `VITE_API_URL`; on failure it prints
  the previous commit and the dump to restore.
- Quote requests from a page, without a cart (brand and quote chantier, lot
  B): `POST /cart/quote-request/direct`, signed in or not (captcha for a
  visitor), from a brand or a product page, with a need and zero to 50
  articles priced by the server (nothing priced comes from the browser).
  The request records where it was made from (`quote_requests.context_type`,
  `context_id`; `notes` up to 2,000 characters, migration `n5e2a8c4f1b3`),
  e-mails the shop with its origin and opens a sales conversation named
  after the brand or product. Storefront: « Demander un devis » block on the
  brand page and link under the add-to-cart button of every product page
  (article and quantity prefilled, editable). Admin *Devis*: a source column
  and filter, and a catalogue article can be added to a quote (at today's
  shop price), so a request with no article still ends in an online order.
  New error codes `cart.quote.context_not_found`, `cart.quote.need_required`.
- Setting `quote_validity_days` (*Commandes et stock*): the validity proposed
  when a quote is issued, 15 days by default (it was 30, hard-coded).
- Brand pages that present and advise (brand and quote chantier, lot A): a
  long text translated (`brands.long_description`, cleaned by DOMPurify on
  the shop), a banner (`brands.hero_media_id`) and « Notre sélection »: the
  recommended models in their order, each with who it is for and a pitch,
  translated (`brand_highlights`, migration `o6f3b9d5a2c4`). A model the
  catalogue no longer shows leaves the selection by itself; the page prices
  it for who asks (`GET /brands/page/{slug}` reads the customer) and lists
  it as a JSON-LD `ItemList`. Admin *Marques*: tabs « Page » (banner, long
  text) and « Sélection » (search, order, label, pitch, translations),
  replaced whole by `PUT /admin/brands/{id}/highlights`. The banner and the
  images of the long text count as uses in the media library.
- Products sold on quote only (lot C): `products.sale_mode` (`direct` or
  `quote`) and `quote_price_hint` (`from`: « À partir de … F », the default;
  `none`: no price), migration `p7a4c1e6b3d5`; a variant follows its parent.
  The cart refuses them (`cart.item.quote_only`) except the cart rebuilt
  from an accepted quote and its checkout; a hidden price is removed from
  the product lists and page, the shipping modes and the offers (the search
  filters and the delivery estimate still use it: see the chantier's §9). The shop shows
  « Demander un devis » instead of the cart button, without a JSON-LD offer.
  Admin: « Mode de vente » on the product form and a bulk « Passer sur devis
  / Remettre en vente directe » (`POST /admin/products/sale-mode`).
- Configurations (lot D1): a list of catalogue products with quantities and
  options (`packs`, `pack_items`, migration `q8b5d2f7c4e6`), shown at
  `/configuration/<slug>` (server-rendered, in the sitemap) with a « à
  partir de » price summing the required components at the customer's
  prices, its availability, and a quote request carrying the components and
  the options ticked (`context_type = pack`). A hidden component makes it
  unavailable, one sold on quote puts it on quote. Listed on its brand's page
  and named on its components' pages (« Fait partie de »). Admin screen
  *Configurations* (`/admin/packs`).
- Configurations bought directly (lot D2): « Ajouter la configuration au
  panier » puts the required components (and the options ticked) in the
  cart, and a discount set per configuration (`packs.discount_pct`, up to
  50 %, migration `r9c6e3a8d5f7`) comes off the required components while
  the cart holds them all in their quantities. A cart keeps one line per
  product, so the discount is read from the cart's content, not from tagged
  lines: a visitor's, merged or reordered cart gets it alike, and lowering a
  component drops it; a unit counts for one configuration, the one worth the
  most first. It goes on the lines' `discount_amount` (the promo-code
  channel invoices and credit notes follow); on a line a promo code also
  covers, the larger applies, never both. Not on an issued quote's order.
  The checkout recap lists the configurations (`CheckoutQuoteResponse.packs`)
  and the cart page shows an estimate (`POST /packs/cart-check`).
- Brand and quote chantier, fixes of the verification of 01/12/2026 and the
  rest of the plan:
  - Configuration discounts: each cart line goes to the discount that wins
    it, the promo code or the configuration (the configuration on a tie). A
    code the configuration matches or beats on every line it covers is no
    longer recorded on the order nor consumed, and the recap says so
    (`discount_notice_code: overridden_by_configuration`); a code winning
    some lines is credited with those only. Orders keep the configuration
    part apart and name the configurations (`orders.pack_discount_amount`,
    `orders.pack_discounts`, migration `s0d7f4b9e6a8`); the invoice, the
    admin order detail, the customer order page and the checkout recap show
    « Remise — code X » and « Remise configuration » with the names. Gift
    cards are never discounted; configuration names are translated in the
    cart, the recap and the customer's order views.
  - Hidden prices: they no longer answer the search price filters nor count
    in the price ranges; a price sort puts the products sold on quote last.
    The product page's delivery estimate no longer reveals them (weight only,
    no option without a weight). A parent's « from » price never takes a
    variant whose price is hidden or cannot be computed; a parent's « Sur
    devis » wins over a variant's « from ». Compare page: « Request a quote »
    for a product on quote. Admin *Produits*: filter by sale mode.
  - Cart: an article switched to quote while in a cart is kept on its line
    at no price and marked `unavailable_code = cart.item.quote_only` (the
    mirror used to fail as a whole); the storefront shows the reason, leaves
    it out of the subtotal; the checkout refuses it, a quote request from the
    cart takes it. Lines installed from an accepted quote keep the quoted
    price and the recap of a quote prices the quote's own lines. Abandoned-
    cart e-mails show « Sur devis » for such a line.
  - Owner decision: an article sold on quote no longer needs a computable
    price to be published (fixed price, weight, customs and currency rate
    checks skipped, in SQL and `publication_blockers()`); without a
    computable price it shows « Sur devis » even with the « from » hint. An
    accepted quote containing it can be ordered; admin *Devis* warns
    « poids / taux de douane manquant » on such lines. Ordering an issued
    quote no longer fails on the account expired by the cart rebuild.
  - Quote requests: a line that cannot be ordered as it stands (variant not
    chosen, archived or unpublishable article) is flagged in admin *Devis*
    and issuing it is refused (`quote.line_not_orderable`); the admin
    catalogue search offers only orderable articles, at the requester's
    price (`GET /admin/quote-requests/{id}/catalogue`); a link to the origin
    page; the validity hint shows the setting. `POST /cart/guest-quote-request`
    prices the items server-side (browser prices ignored). Visitors: the
    captcha is renewed after a refusal, page requests share the public limit
    (5 per 10 minutes). The conversation of a page request names the page.
    With the quotes module off, no « Demander un devis »: « Nous contacter »
    instead (e-mail to the shop when messaging is off too).
  - Brand pages: « Notre sélection » and the grid show a signed-in customer's
    prices (reload in the browser on sign-in and sign-out); merging brands
    keeps the selection, moves the configurations and fills an empty long
    text or banner; the admin search offers only products on sale, the
    brand's first, others tagged « Autre marque : X », and the server refuses
    an archived or inactive one (`brand.highlight_product_unavailable`).
  - Configurations: a gift card or (as a required component) a product
    with variants is refused (`pack.item_gift_card`,
    `pack.item_has_variants`); each component says
    whether it can be bought directly (`buyable`) and a ticked option sold on
    quote turns the purchase into a quote request; estimated delivery delay
    (the longest required component); the admin shows what blocks each
    component; the sitemap lists only complete configurations; unique
    `(pack_id, product_id)` (`uq_pack_items_pack_product`). Adding a product
    already in the cart keeps the line's import mode and price.
  - Media library: an image used by a configuration or only in a brand's
    translated long text can no longer be deleted.
  - Service articles (owner decision): `products.is_service` (migration
    `u2f9b6d1a8c0`) sells installation or setup online: fixed price, always
    orderable, no stock, supplier purchase nor weight, left out of freight,
    customs, grouped departures and supplier orders (an order of services
    only pays no delivery); sellable on quote and as a configuration
    component; invoiced with the product's VAT rate. Admin: « Prestation de
    service » toggle; storefront: « Prestation de service · rien à livrer ».
  - Configurations: a product variant can be a component (owner decision).
    It is shown when its parent is shown and the variant itself is active
    and publishable; it keeps its own name and price (supplement included),
    uses its parent's picture when it has none and follows its parent's sale
    rule. The configuration page links it to the parent's product page with
    `?variante=<id>`, which preselects its options (kept through the slug
    redirect). `GET /packs?product_id=<parent>` lists configurations holding
    one of its variants and names it (`variant_id`, `variant_label`; the
    visibility filter runs before the limit). Admin: component search
    `GET /admin/packs/products`, variants labelled « Parent — 8 Go
    (déclinaison) ». The `pack.item_is_variant` code is removed.
  - Last items of the chantier: a parent with variants shows as « from »
    price the cheapest variant whose price is shown (« Sur devis » when
    none), never its typed base price — on the product page, lists, shipping
    modes (one « from » price only when variants carry supplements, the
    promotion's struck price kept) and offers; supplements are hidden while a
    sibling hides its price; changing a supplemented parent's price refreshes
    its « from » price. Admin *Produits*: the sale-mode filter follows the
    mode the storefront applies (inherited variants included). With the
    Quotes and Messaging modules off, « Nous contacter » falls back to the
    shop's contact e-mail, then its phone (« Nous appeler au … »); the setup
    checklist warns when articles on quote or published configurations have
    no contact channel. Configuration cards and « Fait partie de » show the
    estimated delay. The brand page and the homepage reload the customer's
    prices when another account signs in without signing out.
- Two more back-office roles (`users.staff_role`, grid validated on
  19/11/2026): « Préparateur » (orders read-only, shipping and transport,
  grouped departures — supplier summary without costs —, inventory,
  supplier orders) and « Comptable » (orders read-only, payments and their
  validation, receipts, captures and refunds, invoices, credit notes,
  currency rates, audit log). Each reaches its screens only, server-side by
  allow-list (`CurrentPreparer`, `CurrentAccountant`); neither has the
  messaging, settings, products, prices nor users.
- Homepage, what R2/R3 left: a selection by brand, a carousel layout (one
  row that scrolls sideways) for the product sections, and a chosen
  category with its own image and a label in each language (migration
  `d4e5f6a7b8c0`). The shop's social network pages are a setting
  (`shop_social_links`), given to search engines as the homepage
  `Organization.sameAs`.
- Brand sheets, what was left: the description is translated (admin
  *Marques*, migration `c3d4e5f6a7b9`), the product page names its brand
  and links to its page when the sheet is validated and shown
  (`brand_name`, `brand_slug`; also in the product JSON-LD), and the
  storefront sitemap lists the brand pages (`GET /brands/sitemap`).
- Messaging outside the hours: the customer page and the contact page say
  when the team is back (« We will answer from Monday 08:00 »), computed in
  the shop's zone (`open_now`, `next_opening`, `next_opening_days` of the
  messaging info).
- The customer service role reads quote requests (list, detail, PDF), as
  the role grid planned; issuing and following up stay with sales.
- Personal homepage sections (chantier accueil et messagerie, lot A5):
  « recently viewed » (kept in the browser only, visitors included), « buy
  again », the wishlist and the order in progress for a signed-in customer
  (never on a visitor's page, never empty); `GET /product/by-ids`. The
  homepage `Organization` JSON-LD names the logo and the contact page.
- Homepage preview, calendar and SEO (chantier accueil et messagerie, lot
  A4): the admin opens the storefront with the drafts, at a simulated date,
  for visitors or customers of a price group, through a 15-minute token of
  its own type tied to the administrator's security stamp and carried in the
  address fragment (`POST /admin/homepage/preview-token`,
  `GET /homepage/preview`, never cached); the admin lists the sections
  starting or ending in the next 30 days; the homepage title and
  description for search engines are typed and translated in the admin
  (`/admin/homepage/seo`) and server-rendered.
- Homepage sections of lot A3 (chantier accueil et messagerie, R4 to R7): an
  announcement above the header of every page but the checkout (one at a
  time, closable, remembered in the browser, part of the server render), a
  reassurance band (2 to 4 pictograms from a closed list, each text
  translated), a brand strip (best-stocked validated brands with a logo, or
  hand-picked) and a free text block with an optional image (cleaned by
  DOMPurify). `GET /homepage/announcement`.
- Brand sheets (chantier accueil et messagerie, lot BR): every product is
  linked to a brand (`products.brand_id`) from the supplier's manufacturer
  name; spellings are gathered by a normalized key (case, accents, company
  suffixes) and by aliases (`brand_aliases`). An unknown name creates a brand
  « to validate », shown on the shop once the admin checks it. The migration
  links the existing products; a worker job relinks every hour (new imports,
  edited names). Admin screen *Marques*: validate, rename, page address, logo
  from the media library, aliases, merge two sheets, link now. The catalogue
  facet names a validated brand once and its filter finds every spelling; a
  brand page `/marque/<slug>` (server-rendered title and description,
  breadcrumb) and `GET /brands/showcase` for the homepage brand strip.
  `preFetch` is enabled on the storefront for pages whose title comes from
  loaded data.
- Messaging between customers and the shop (module *Messagerie*, Admin →
  Modules): a customer writes to customer service, technical support or
  sales from *My account → Messages* (topic → channel, optional order /
  product / quote request / group request of their own), follows the
  answers there, settles or reopens a request. The header carries a
  « Write to us » button with the number of unread answers. The team works
  in the back-office *Messaging* screen: queue by tab (to do, mine, waiting
  for the customer, resolved, all), channel filter, search (number,
  customer, e-mail, order), take / release / resolve / transfer with a
  confirmation before taking over a colleague's conversation, internal
  notes the customer never sees, move to another topic; traced events. A
  message unread for ten minutes is e-mailed once per wave — to the
  customer without its content (new preference `notification_messages`,
  migration `e3f4a5b6c7d8`), to the holder or the channel's address
  (`email_support`, `email_contact`) else the superusers, in the
  operator's language. A conversation held three days without an answer
  goes back to the queue. Opening hours (08:00–17:00, Monday to Friday)
  and the response time shown (24 h, or measured: 80th percentile in
  business hours over 90 days) are settings (*Messaging* category).
  `EMAIL_CONTACT` defaults to `contact@natimai.solutions`.
- Messaging, files and retention: a customer or the team joins a photo or a
  PDF to a message (5 MB, at most 20 per conversation). The type is read
  from the bytes (PDF, JPEG, PNG, WebP, HEIC), the file is scanned by the
  antivirus before being stored, and an image is re-encoded without its
  metadata (no GPS position, no camera); an iPhone HEIC photo becomes a JPEG
  (new dependency `pillow-heif`). A file joined to an internal note never
  reaches the customer. Retention: a visitor's conversation is deleted six
  months after its last message, a customer's resolved conversation five
  years after (settings), with a notice e-mailed 30 days before; the
  customer can download a conversation as text or keep it one more year.
  The account export holds the conversations' messages (never a note), the
  account erasure deletes the conversations and their files.
- Public contact page `/contact` (« Write to us » in the header and the
  footer for a visitor): topic, name, e-mail, phone, company, message;
  Turnstile when configured, a honeypot, limits per address and overall,
  and the same answer whatever happens — nothing is e-mailed to the address
  typed, nothing tells whether it has an account. The team's reply reaches
  the visitor by e-mail with the answer and a single-use link (30 days, not
  re-sendable from the e-mail journal) to continue on the site: signing up
  through it creates a verified account, or signing in with the account of
  that very address, and the visitor's conversations of that address are
  attached to the account (`/contact/suite/<token>`).
- Quote and price-group requests in the messaging (lot MSG5): a quote
  request (account or visitor) opens a sales conversation attached to it —
  an acknowledgement where the answer comes; issuing the quote posts « your
  quote is ready » there (no second e-mail), the quote's internal comment is
  written as an internal note. A price-group request opens a conversation
  for the proofs, and the approval or refusal (with its reason) is posted
  there, the customer being told by the usual « a reply is waiting » e-mail.
  *My quotes* links each request to its conversation; the back-office
  conversation links to the order, quote request or group request.
- Back-office team roles (lot ROLE): a superuser gives an account the role
  « customer service » or « sales » (*Users* → edit; migration
  `d8f9a0b1c2d3`). The member signs in to the back-office like an
  administrator — two-factor authentication, admin network, admin origin,
  sign-ins journaled — and reaches, by allow-list, the messaging of its
  channels (customer service and technical support / sales), the orders
  read-only and, for sales, the quote requests; never costs, margins,
  refunds or settings. The menu and the navigation follow the role. A
  conversation of another channel reads as missing; a transfer goes to
  someone whose role covers the channel; the team's unread e-mails go to the
  members of the channel before the channel's address. Changing a role ends
  the person's open sessions.
- Messaging shortcuts (lot MSG3): « A question about this product? » on the
  product page, « A problem with this order? » on an order, « Talk to a
  salesperson » in *My group* — a request pre-filled with its topic and what
  it is about (the customer's messages), or the contact page pre-filled for
  a visitor. Beside a thread, the team sees the customer: price group,
  phone, last five orders (linked) and loyalty points.
- The team's tools (lot MSG4): prepared answers (*Prepared answers* screen —
  per channel or for all, translated; variables `{prenom}`, `{commande}`,
  `{numero}`) inserted in a thread in the customer's language; a price group
  marked « priority in the messaging » puts its customers' conversations
  first in « To do », with a badge; a morning digest e-mails each member the
  counters of their channels (never a message). Migration `e9a0b1c2d3e4`.
- Homepage sections: the homepage is an ordered list of sections set in the
  admin (*Site homepage*) — hero, banners, category tiles, « favourites »
  and « most viewed » products — each with an optional title and subtitle
  (translated), its size (number of items, period of the most viewed),
  published or hidden, and an **audience**: everyone, visitors only,
  signed-in customers, some price groups, some languages. The order is saved
  in one call (`PUT /admin/homepage-blocks/order`, 409 when the page changed
  meanwhile). `GET /homepage` is the visitor's page (it reads no identity);
  `GET /homepage/personal` is the signed-in customer's (their sections,
  their prices, `no-store`). One live hero per period **and per audience**.
  Migration `d2e3f4a5b6c7` turns today's fixed sections into rows, in the
  same order: nothing changes on screen.
- Homepage selections (lot A2): a « product selection » section takes its
  products from a source — hand-picked (searched by name or SKU, ordered),
  a category with its sub-categories, new arrivals, products on promotion,
  most viewed or best sellers over a period — with its size and order
  (newest, price, name). The « categories » section shows either the main
  categories (as before) or categories chosen in order, each with an
  optional label (migration `c7e8f9a0b1c2`, table `homepage_block_items`).
  A selection never shows a product the catalogue hides, nor a product
  already shown higher on the page.
- Tests: the freight from the product page to the invoice (one freight,
  billed once), two checkouts truly in parallel on one cart (two sessions:
  one order), and `scripts/release/deploy.sh` run for real with fake
  docker/curl (dump before migrating, rollback when the new version does not
  start or is never ready, no migration without a dump).
- A job arq gives up on before running it (expired in the queue, past its
  tries before it could start, unknown function) is journaled as failed and
  alerts, like a job that ran and failed: arq only stored a result read by
  no one, and « État du système » kept the task « ok ». Review of 17/11/2026.
- A departure carries an import mode (`grouped_departures.service_level`,
  optional): an order whose lines share one mode joins the next departure of
  that mode, else one carrying no mode — an order paid by sea went with the
  next air departure and showed its date. The storefront shows the departure
  of the mode chosen on the product page and of the cart's mode at checkout
  (`GET /grouped-departures/next?service_level=`). A supplier has a lead time
  (`suppliers.lead_time_days`), added to each mode's delay on the product
  page when the article is not in local stock (`supplier_lead_days`).
  Migration `b9c0d1e2f3a4`. Functional audit D1.
- A deposit order partially refunded keeps its status too and follows its
  departure: its balance (total − deposit) stays right, the refund lowering
  what is owed and what was paid alike. A refund made before the invoice
  (issued with the balance) had no invoice to correct, so its credit note
  was skipped and the invoice billed the whole total: issuing the invoice
  now credits every completed refund without a note.
- A recurring departure left open below its threshold past its cut-off
  opens its following departure in advance: the new orders go there while
  the admin decides (they were attached to no departure). The link
  (`grouped_departures.next_departure_id`, migration `a8b9c0d1e2f3`) keeps a
  later close from opening a second one. Decision of 18/11/2026 (option B).
- A route into a customs clearance place must carry a mode (rapide,
  économique…): saving one without is refused
  (`shipping_route.import_mode_required`). The article price holds the
  freight of the routes with a mode while the checkout leaves out every route
  ending where customs clear: such a route's freight was billed nowhere. An
  inactive route is exempt (an old one can still be switched off); the active
  ones saved before are listed by the setup checklist. Decision of 18/11/2026.
- The fixed fee of an import route (the forwarder's fee per shipment,
  `base_price`) was billed nowhere: neither in the article price nor at
  checkout. It is now spread per billable kg (actual or volumetric weight,
  whichever is higher) over the weight of a departure at its threshold,
  entered on the route (`import_fixed_basis_kg`, migration `f7a8b9c0d1e2`):
  rate = price per kg + fee ÷ that weight, the same on the product page, the
  cart, the order line's cost and the cached catalogue price. The route form
  shows the resulting rate. The setup checklist blocks while imported
  articles have no import route carrying a mode, or an import route has a
  fee and no weight to spread it over. Decision of 18/11/2026.
- A stuck worker restarts (Z3, decision of 18/11/2026): the worker ends
  itself when its event loop is blocked for 5 minutes or Redis is unreachable
  for 3 (`app/core/worker_watchdog.py`), so Docker starts a fresh one; a
  server cron (`scripts/ops/restart-unhealthy.sh`, every 5 minutes) restarts
  any container Docker reports unhealthy and alerts, and stops after 3
  restarts in an hour. DEPLOYMENT.md §12.1.
- A separate billing address (decision of 18/11/2026): an address carries
  an optional business id (n° TAHITI, SIRET…); at checkout « Facturer à une
  autre adresse (société) » picks one, frozen on the order (`billing_name`,
  `billing_address`, `billing_tax_id`, migration `e6f7a8b9c0d1`) and printed
  as the buyer on the invoice and the credit notes, tax id included. The
  admin order page shows it.
- « Payer ma commande » warns when a transfer, cheque or cash payment is
  announced and not received yet: a customer who already sent it would pay
  twice (decision of 18/11/2026: a warning, not a refusal).
- The order's address is built by the server from the saved address
  (`shipping_address_id`): company, street, city, country; the recipient and
  the phone have their own columns (`orders.shipping_recipient`,
  `orders.shipping_phone`, migration `d5e6f7a8b9c0`). The storefront used to
  compose the text, recipient and phone inside, and the invoice took it as
  the buyer's address. The order pages and the e-mail show the three; the
  address cards (checkout, account) show the recipient, the company and the
  phone, and say when the recipient is missing. Review of 17/11/2026.
- A partial refund no longer moves a fully paid order to
  « PartiallyRefunded » whatever its progress (it then followed its departure
  no more): the order keeps its status, the refund shows on the payment and
  its credit note. A deposit order keeps the old rule until its balance
  deducts refunds. Review of 17/11/2026.
- « État du système » tells a stopped worker (no health key in Redis) and a
  scheduled task that missed its next run by more than 20 minutes (« En
  retard », worked out from its cron), instead of « ok » on the last success.
  The events the poller gave up on (FAILED) are listed, with « Relancer »
  (back to pending, attempts reset) and « Écarter » (closed, then purged by
  the retention). A replay is claimed in one statement: two clicks no longer
  replay twice. Review of 17/11/2026.
- The generic order update (`PUT /order/{id}`) checks a status change
  before writing anything: the other fields used to be saved, then the
  status refused. Review of 17/11/2026.
- Storefront: at sign-in the visitor's server cart catches up with the local
  one before the merge (an article added just before the session came back
  was dropped by it); the cart store's fallback messages are translated.
  Back office: changing a departure's status from its edit form asks the
  same confirmation as « Étape suivante » (it moves every order and e-mails
  each customer). Review of 17/11/2026.
- The checkout estimate counts distinct refused promo codes, not answers: it
  is re-asked at every change of the checkout, and ten re-quotes of the same
  expired code locked every code out for 10 minutes. Review of 17/11/2026.
- The order confirmation e-mail names the products in the customer's
  language, prints the estimated delivery on the shop's clock (it was a day
  early every afternoon at Tahiti), and for a pickup shows where to collect
  the order instead of the customer's address. Review of 17/11/2026.
- No more « handler abandoned » alerts for nothing: the credit note of a
  refund no longer waits for an invoice when the capture did not cover the
  order (parked for review, never invoiced), and the balance of a deposit
  order is not requested from an erased account (anonymised address).
  Review of 17/11/2026.
- Task alerts: a supplier health probe answering « unhealthy » now counts as
  a failure (it alerted nobody); the one-article Icecat task is no longer
  journaled (an article Icecat does not know marked « the » task failed);
  `last_alert_at` is stamped once the alert is out, not before (a webhook
  down at that moment silenced the task for 6 hours). Review of 17/11/2026.
- « État du système » lists the open group departures past their cut-off
  (threshold not reached, waiting for the admin), with how long, and turns
  « à surveiller ». The 15-minute cron no longer asks the supplier for the
  live stock of a departure it then leaves open: only one that closes is
  checked. Review of 17/11/2026.
- A waiting payment that already carries money received at the counter,
  left open when its part is paid by another payment, now alerts the shop
  (`ALERT_WEBHOOK_URL`: order, amounts received, what to do) instead of a log
  line only. Review of 17/11/2026.
- The checkout takes an `idempotency_key`, chosen by the storefront once per
  submission (a changed cart is a new one) and kept across a reload: a retry
  whose first attempt went through — its response lost to a timeout — gets
  that order back (`replayed`, the storefront opens the order's page) instead
  of a second order, and the cart the retry rebuilt is emptied. Two attempts
  in flight meet on a unique index (`orders.checkout_key`, migration
  `c4d5e6f7a8b9`) before any stock or payment is touched; a double click that
  finds its cart ordered gets the order too. The storefront now handles
  `cart.already_checked_out` (another tab). D5, review of 17/11/2026.
- The import mode the customer paid for (rapide, économique…) shows on the
  back-office order page, under each line — the shop ships by it —, on the
  customer's order page and in the confirmation e-mail, by its customer label
  (kept for a route withdrawn since). It follows a quote request, the issued
  quote and its acceptance into the cart, and « commander à nouveau » (an
  article already in the cart keeps the cart's mode; a mode no longer on
  offer falls back to the default one). Review of 17/11/2026.
- The order confirmation e-mail lists the lines, the delivery mode, the
  delivery address, the group departure and the estimated delivery, in the
  customer's language (functional audit M4).
- A delivery address carries the recipient's name, an optional company and a
  phone for the carrier, optional (migration `d0e1f2a3b4c5`), prefilled from the
  profile; the order keeps them in its address text (functional audit M8).
- Back office → « État du système » (`GET /admin/system-status`): the last
  run of every background task (succeeded, with errors, failed, and the
  error), the outbox backlog and its oldest pending event, the e-mails given
  up in the last 24 h or stuck in the queue, the age of each currency rate,
  and whether the e-mail provider and the alert webhook are configured.
- Every background task run is journaled (`task_runs`, migration
  `b8c9d0e1f2a3`) and a failure — an exception, or a result reporting errors
  (the price and stock sync returned « success » with errors) — posts to
  `ALERT_WEBHOOK_URL`, on the first failure then at most every 6 hours.
- An e-mail given up after its retries alerts the shop (at most once an
  hour): an expired provider key stopped every e-mail without a sound.
- `docs/internal/CHANTIER_BLOG.md`: plan (delivered on 01/12/2026) for a « Conseils »
  blog: articles citing products and configurations, writer and editor roles
  with review from the first lot, quote requests from an article, SEO, lots;
  decisions taken on 01/12/2026. The newsletter is recorded in the work plan
  as a chantier to plan.
- `docs/internal/CHANTIER_MARQUES_DEVIS.md`: plan (nothing delivered) for
  richer brand pages, quote requests without a cart, quote-only products and
  product configurations, with the decisions it waits for.
- `docs/internal/AUDIT_FONCTIONNEL_2026-11.md`: functional audit (are the
  features solid, which ones are missing), three parallel reviews of the
  customer journey, the back office and operations, and the business engine.
- `docs/internal/AUDIT_2026-11.md`: security, functional and UI/UX audit of
  the stack before opening (findings verified against the code, with file,
  scenario and fix). The pre-opening fixes it calls for are tracked in
  `docs/internal/PLAN_DE_TRAVAIL.md`.
- `docs/GUIDE_INTERFACE.md`: the interface rules shared by the storefront and
  the admin, on the model of natimai-paie, and the design skill they override
  (`design-taste-frontend`, frozen copy under `.claude/skills/`, recorded in
  `skills-lock.json`; `.gitignore` now keeps `.claude/skills/`).
- Admin home → « Mise en route »: a start-up checklist computed from the data
  (`GET /admin/setup-checklist`): seller legal identity, shop e-mail for
  alerts, an active payment method, an online catalogue, products hidden for
  a missing customs rate or weight, and two zeros to confirm (transport
  insurance rate, clearance places without a fee per declaration). Each line
  links to the screen that settles it; the section disappears once every
  point is done. The settings screen opens a category from `?category=`.
- Integrity chain of the accounting documents: each invoice and credit note
  stores the SHA-256 of the previous document of its series and fiscal year
  and of its own frozen content (`previous_hash`, `chain_hash`, migration
  `f6a7b8c9d0e1`). `GET /admin/invoices/integrity` recomputes every chain and
  names the documents changed, deleted or inserted after issuance; Admin →
  Factures → « Vérifier l'intégrité » shows the result. Documents issued
  before the chain are sealed, in number order, by the next issuance of their
  series and year.
- Admin → Logistique → **Modes de livraison**: a screen always shown, simple
  mode included (it does not depend on the "Trajets et lieux" module), where a
  shop sets what the customer picks at checkout and its price. A delivery mode
  is a translated mode (in-store pickup, home delivery, air freight, sea
  freight, or a custom code), a flat price, a free-shipping threshold and a
  coverage (everywhere or some zones); weight pricing, the internal name,
  origin and destination stay under folded sections. Origin defaults to the
  main warehouse and the destination is inferred. Each mode can be switched
  off without deleting it. A pickup place can be created from the dialog, and
  pickup at the main warehouse itself is accepted.
- "Trajets et lieux" uses the same dialog for delivery modes; its route
  dialog now only covers logistics legs (service level stays there).
- A classic shop (`SEED_FRENCH_POLYNESIA_LOGISTICS=false`) gets a main
  warehouse at start-up when none is flagged: a lone existing warehouse is
  flagged, none creates "Entrepôt principal" under the shop country, several
  leave the choice to the admin. The delivery modes screen also offers to
  create it.
- Several pickup points for one pickup mode: each pickup route (transport
  mode `pickup`) is its own offer at checkout, one per pickup place, and the
  customer picks theirs. The last-leg options list one entry per point,
  `GET /cart/me/checkout-quote` and `POST /cart/checkout` take the chosen
  `pickup_place_id` (omitted: the mode's best point, as before). Other modes
  keep one offer per mode. In the admin, creating a pickup mode accepts
  several places (one route per place); a place already offered for that
  mode cannot be picked again.
- Admin → Trajets et lieux is split into three views (Trajets, Lieux, Zones de
  livraison) chosen with a segmented control and kept in the URL
  (`?view=zones`). Zones (country, region, island, municipality) are listed
  as a tree and have their own form (parent zone, postcodes); places
  (warehouse, shop, port, airport, supplier, address) keep the address,
  warehouse, customs and dropshipping fields. Place types and service levels
  are shown translated. The places table has five columns (code under the
  name, zone under the city, warehouse / customs / origin / dropshipping as
  tags) and fits without horizontal scrolling from 1024 px. The routes table
  has five columns (transport, service level and lead time under the name;
  free-shipping threshold under the tariff; the delivery mode or "final leg"
  as a tag) and fits from 1024 px too.
- Help panels: "Trajets et lieux" explains zones, places and routes (folded
  once closed, remembered per browser); "Modes de livraison" shows three setup
  examples (in-store pickup, flat fee, price by destination), open while no
  mode exists.
- Help panels on more admin screens, all built on one `HelpPanel` component
  (collapsible, numbered steps or icons, a closed panel stays closed per
  browser): the path of a parcel on Expéditions; the life of a grouped
  departure (open, close, ordered, transit, distributed) on Départs groupés;
  the three supply methods on Fournisseurs; "what the customer pays" (group
  price, promotion, discount code, gift card) shared by the four pricing
  screens; the path of a manual payment shared by Moyens de paiement and
  Validation des paiements. A shared panel marks the step of the current
  screen and folds on all its screens at once. The texts follow the code
  (pricing, checkout discount, shipping and departure services).
- Pickup modes take a pickup place; its postal address (new fields on physical
  places) is returned by the last-leg options endpoint (`pickup_place`) and
  shown to the customer at checkout under the delivery choice.
- Storefront: delivery modes without a customer label are shown with a
  translated label instead of their technical code.
- Logistics routes: an import route's form says how its freight is billed
  (the price of an imported article is the only computation that counts the
  volume), by weight or volume (the greater) or by actual weight only. By
  volume, the kg counted per m³ can be set (empty = 167 by air, 1 000
  otherwise), and the tariff can be entered per m³: it gives the price per
  kg (÷ kg per m³). A worked example shows what a 5 kg, 0.06 m³ parcel is
  billed (the spread fixed fee included), and says when the price per kg,
  kept to the cent, changes the tariff typed per m³. Stored in
  `route_metadata` (`billing_basis`, `dim_factor_kg_per_m3`), which the
  freight already read; an unknown basis or a factor that is not a positive
  number is refused at save time (not read, so not checked, by actual
  weight) (`shipping_route.billing_basis_invalid`,
  `shipping_route.dim_factor_invalid`).
- Admin order detail: a payment awaiting validation (cheque, transfer, cash,
  purchase order) can now be rejected from the order, not only approved or
  collected. The order and « Validation des paiements » share the same
  buttons and dialogs (`PaymentDecisionActions`: documents, approve /
  collect, reject); the reject dialog says what follows (customer e-mail,
  order to « Paiement refusé », stock released); with instalments already
  received on a manual payment, Reject is disabled and says to cancel them
  first. The order's payments gain `is_document` and `awaiting_validation`
  (same rule as the validation list).
- Restock rules for the warehouse stock: each product may carry a restock
  threshold and target for its local stock (the shop-wide default threshold
  is the new setting `restock_default_threshold`, 0 = no rule; a product's
  own 0 switches it off; the target defaults to twice the threshold, and so
  does a target not above the threshold that applies). The
  admin Inventory page gains a « To restock » view (local stock, threshold,
  target, quantity to order, sales over 90 days of paid orders), the menu
  shows how many products are due, and the product form edits the threshold
  and target. A daily e-mail, in the operator's language, tells the
  preparers and superusers which products newly fell to their threshold —
  each product once per crossing, again only after its stock went back
  above it (re-armed at once by a stock adjustment or an order's released
  reservation, else by the next daily run).

### Changed

- `scripts/release/update.sh` forgets `.deployed_tag` after a build on the
  server, so a failed run of the Deploy workflow no longer rolls back to an
  older GHCR tag instead of the images in service.
- Backups (`scripts/backup/backup.sh`): the off-server copy is organised by
  day (`<remote>/<YYYY-MM-DD>/db_….dump`); the files bucket is mirrored to
  `<remote>/files`, a file deleted or replaced in it moving to
  `<remote>/files-removed/<YYYY-MM-DD>/`; day folders older than
  `OFFSITE_RETENTION_DAYS` (90) are deleted. The script asks the `api`
  container where the files are: with a bucket it no longer archives the
  (unused) volume, and a missing `STORAGE_RCLONE_SOURCE` fails the run
  instead of a warning.
- Backup documentation rewritten (DEPLOYMENT.md §12): one remote, the two
  bucket names, `no_check_bucket`, a first run by hand, a user crontab, and
  the restore from the off-server copy. The `/etc/cron.d` file
  `scripts/backup/ecommerce-backup.cron` is removed. The R2 move (§3.9) uses
  the root `.env` (not `backend/.env`), notes the EU endpoint, and gains a
  last step to retire the local volume.
- Backend tests run in parallel (pytest-xdist, new dev dependency; CI:
  `coverage run -m pytest -n auto`, then `coverage combine`): the full suite
  went from about 19 to 8 minutes on 4 CPUs. Each worker uses its own test
  database (`…_test_gw0`, …, created on first use), and the per-test schema
  is rebuilt in autocommit, so parallel workers no longer exhaust Postgres'
  lock table. The AI route tests use a fixed id in their parameters, so every
  worker collects the same test ids.
- The save logic of configurations (packs), categories, editable pages,
  homepage sections and SEO, and characteristic definitions moved to services
  shared by the admin routes and the AI draft acceptance; manual saves behave
  as before. A configuration's components are now updated in place and keep
  their ids across saves (`AdminPackItem` and `HomepageSeoPublic` expose `id`).
  The homepage free-text section uses the rich-text editor.
- Catalogue: the manufacturer filter (`?mfr=`) follows the brand sheet like
  the « See the brand page » link: the sheet's name, an alias or a spelling
  with the same key (« HP Inc. », « Hewlett-Packard ») lists the brand's
  products plus the products not linked to a sheet yet whose supplier
  spelling has one of its keys; the manufacturer facet counts those under the
  sheet, so a facet row and its results always agree (the key is computed in
  SQL, `brand_key_sql`, word for word as `brand_key`). A name with no shown
  sheet (unknown, awaiting validation or hidden) keeps the previous text
  match. Texts that merely contain an alias (« HP Inc. Printing ») are no
  longer pulled in. The name is resolved once per search in a fixed number of
  queries, and the brand-page link reuses it.
- Admin, wide lists (continued): Users, Logistics routes (zones, places,
  routes), Grouped departures, Invoices and Credit notes get the « … » menu
  (with a spinner) and the per-user column chooser. On Users and Logistics the
  row opens the edit form; on Grouped departures it selects the departure, and
  an order row of its detail opens the order (Ctrl/Cmd-click: new tab).
  Invoices and credit notes have no record screen: menu (PDF, order) and
  columns only.
- Product form: « The base product stays orderable as is » is shown, checked,
  when creating a product too (with a note that variants are added once the
  product exists); the price warning stays for editing.
- Admin, wide lists (Products, Suppliers, Categories, Quote requests, Blog,
  Orders): the whole row opens the record (checkboxes, image, inline fields,
  toggles and buttons keep their action; the name is a keyboard link;
  Ctrl/Cmd-click opens an order in a new tab), secondary actions sit in one
  « … » menu (with a spinner while one runs), and a « Columns » chooser keeps
  each staff member's choice in this browser. Products: Origin hidden by
  default, compact table, image enlarges on click. Shared `useTableView`,
  `ColumnChooser`, `RowActionsMenu`, `RowLink`.
- Variants: « The base product stays orderable as is » (`variants_optional`)
  is on by default for new products (migration `b3d7f1a9c5e2` leaves existing
  products unchanged). The product form warns when the base product then has
  no price of its own (it would not be published, nor its variants).
- Homepage brand strip, automatic mode: validated brands with products on
  sale, logos first then the brands without a logo shown by their name (also
  in manual mode); the admin labels the mode « Automatic (validated brands
  with products on sale) » and explains an empty strip
  (`GET /admin/brands/showcase-status`).
- `FRONTEND_HOST` defaults to `http://localhost:3000` (compose storefront)
  instead of `5173`, where nothing runs; a local value outside `local` is
  warned about at start-up. The admin's homepage and article preview dialogs
  show the storefront address and warn when it cannot be right.
- The admin audit log records the state-changing requests of every
  back-office user, not only superusers.
- Fewer CI runs: draft pull requests run nothing; a new push cancels the running
  CI of the same PR; CI and Security no longer run again on the merge to `main`
  (weekly run and manual runs instead; `deploy.yml` accepts the green CI of the
  merged PR's head); the API types check runs inside the frontend job;
  gitleaks, pip-audit and pnpm audit run in one job, the audits only when a
  manifest or lockfile changed; every job has a
  `timeout-minutes`; Dependabot opens at most two grouped PRs a month
  (JavaScript + Python, Docker + actions). The single required status is
  « CI verte ».
- Messages to the operator — the alerts posted to `ALERT_WEBHOOK_URL`, the
  staff notifications of payment events, the quote request e-mailed to the
  support — are written in the operator's language: the new setting
  `operator_locale` (Settings → Display; `OPERATOR_LOCALE`), the shop's
  default language when empty. They were French only. Each message is a key
  of `app/core/operator_messages.py`, in English and French.
- The API is language-agnostic (decision of 18/11/2026): an error is a code,
  its details and an English fallback message — every `AppError` message is
  now the English text of the shared catalogue
  `shared/utils/src/apiErrors/{en,fr}.json` (357 codes), `{placeholders}`
  filled from `details`. The server no longer translates (`Accept-Language`
  no longer changes an error; `app/core/error_messages.py` is gone). The
  storefront and the admin translate the code from the catalogue
  (`apiErrorText` in `@app/utils`) and fall back on the server's message;
  their success texts come from their own i18n files. The API's success
  texts are English too. Every literal error message is aligned on the
  catalogue's English text (« No active cart found » → « Your cart is
  empty. »); runtime texts (`str(exc)`, a provider's answer) are kept. A
  promo code refusal carries its reason (`details.reason`; the checkout
  estimate adds `discount_error_code` and `discount_error_details`), and
  the catalogue has a text per reason (`checkout.discount.refused.expired`…);
  coupon validation (`POST …/validate-coupon`) answers reason codes too. `signup.guest` answers `signup.email_exists` for an
  address with a full account. A backend test fails when a raised code is
  missing from the catalogue, a placeholder is not in the raise's details, or
  a message is French.
- An order with a deposit is paid with a single payment method, deposit and
  balance alike (`payment.method.must_match`): its fee is spread over both
  parts. Another method is accepted only when that one can no longer be used
  (switched off, no longer offered, amount above its ceiling).
- The payment that settles a part closes the other payments still waiting on
  it (a transfer announced at checkout, then the order paid by card): they
  stayed « en attente de validation » on a settled order.
- « Payer ma commande »: an order still entirely unpaid can be paid with
  another payment method — it is re-billed that method's fee (total and fees
  follow, up or down) instead of « ce moyen n'a pas les frais de la
  commande ». The page shows the fee of each method and the new total. A
  deposit or a balance keeps the order's amount: only the accepted methods
  are listed.
- Front: a Vitest design guard (`shared/ui/src/design-guard.test.ts`) over
  both apps and `shared/ui` refuses Material colours, `bg-white`, colours picked
  from `$q.dark`, hard-coded colours and `!important` outside the token files,
  and breakpoints off Quasar's scale. Status screens return a `StatusTag` tone
  (`orderStatusTone`, `quoteStatusTone`…) instead of a Material colour
  translated by `toneOf`, which is gone; 20 of the 28 `!important` are removed
  (more specific selectors, or the `--q-*` variable Quasar reads), the 8 left
  are justified in `tokens.scss`. New tokens: `--n-paper` (QR code background,
  white in both themes), `--n-shadow-up`.
- Front: one source for the Quasar Sass variables and the theme preference
  (`shared/ui`); each app keeps its own storage (cookie for the SSR
  storefront, localStorage for the admin). Radius and spacing tokens
  (`--n-radius*`, `--n-space-*`, Quasar's spacing scale) replace 83 hard-coded
  radii, pixel-identical.
- Front: breakpoints on Quasar's scale only (600 / 1024 / 1440 px). Phone
  tweaks moved from 767 to 599 px, so a portrait tablet (600–767 px) gets the
  wider layout (3-column product grid, side-by-side banners); the product grid
  and product page switch to 3 columns / the narrower buy column under
  1440 px instead of 1280; the storefront footer stays stacked up to 1023 px;
  the admin product form stacks under 1024 px. The admin order detail and
  settings navigation follow the width left by the side menu (container
  queries) instead of a screen width.
- Admin: the 20 form fields that had no label (placeholder only, or nothing
  in a table cell) now have one for screen readers: the four list searches,
  and the table inputs of margins, reception, deposits, price groups, product
  origin, quote lines and category pairs (column label and row, e.g.
  « Acompte (%) — Professionnels »). The SKU allowlist gets a visible label.
- Admin: the « modifications non enregistrées » guard now covers the form
  dialogs of Codes promo, Cartes cadeaux, Transporteurs, Taux de TVA, Douanes,
  Utilisateurs, Fournisseurs (supplier form, SKU allowlist), Trajets et lieux
  (place, route), Modes de livraison (delivery mode, new pickup place) and
  Départs groupés (departure, purchase order, reminder). Escape, a backdrop
  click, Cancel or leaving the screen asks before dropping typed edits.
- A transfer, cash or cheque order (and a purchase order) reaches the shop as
  « Nouvelle commande à traiter » (support e-mail and Slack) with its order
  number and amount, instead of the raw `payment.awaiting_validation` /
  `payment.document_required` event. The admin payment e-mail never showed
  the amount (it read `amount`, the events carry `total_amount`): fixed.
- The PayZen IPN records its events in the shared provider journal
  (`payment_webhook_events`), like PayPal: one row per transaction status
  (`<trans_uuid>:<trans_status>`) with what was done with it (applied,
  duplicate, conflict, amount_mismatch, ignored). A replay of a recorded IPN
  is acknowledged without being looked at again.
- Unhealthy-container restart (`scripts/ops/restart-unhealthy.sh`): installed
  like the nightly backup, one line in the repository owner's crontab
  (`scripts/ops/ecommerce-autoheal.cron` now shows that line, no more
  `/etc/cron.d` file), logging to `logs/autoheal.log` and counting under
  `logs/`. `ALERT_WEBHOOK_URL` and `COMPOSE_PROJECT_NAME` are read from the
  root `.env` when the environment does not set them (only those keys; the
  file is never executed), so the webhook is configured once. The nightly
  backup reads `ALERT_WEBHOOK_URL` the same way (`scripts/lib/dotenv.sh`).
  Upgrading: remove the former file before adding the crontab line
  (`sudo rm -f /etc/cron.d/ecommerce-autoheal /var/log/ecommerce-autoheal.log
  /var/tmp/ecommerce-autoheal-*.log`), or two autoheals run with separate
  counts (docs/DEPLOYMENT.md §12.1).
- Changelog: a pull request adds its entry as a file under `changelog.d/`
  instead of editing `CHANGELOG.md`, where every PR inserted at the same place
  and each merge put the others in conflict.
  `scripts/release/changelog.py release X.Y.Z` folds the fragments (and the
  entries still under « [Unreleased] ») into `CHANGELOG.md` before a tag;
  `check` runs in CI on every PR, and the script has its own tests in the
  « scripts » job.
- CI and security scans: a pull request that only touches documentation
  (Markdown, `docs/`, `changelog.d/`) no longer runs the test jobs, CodeQL or
  the image builds and Trivy scans; gitleaks still runs, and « CI verte » goes
  green.
- Products: an article with no supplier is priced locally (`domestic`: cost,
  margin and tax, no import freight nor customs) by default. At creation the
  server applies it when the payload sets no pricing mode, no supplier and no
  origin place (an origin place set by hand keeps deciding the customs
  regime, a service stays at its fixed price); removing the supplier of a
  manual article priced `import` switches it to `domestic`, unless the same
  edit sets the mode or the article keeps an origin place set by hand. A cost
  in a foreign currency (a price paid abroad, which has not yet borne the
  freight and the customs) always keeps the import formula. The product form
  follows the same rule: a new article starts at « Local » (« Prix TTC
  fixé » in a simple shop) and, until the admin picks a mode, goes back to
  « Import » when an origin place or a foreign cost currency is chosen; an
  imported article switches to « Local » when its supplier is cleared. An
  article detached from a supplier (« Détacher ») keeps its mode: its cost is
  still the supplier's price and its origin place stays. A data migration
  converts the existing articles with no supplier, no origin place, a cost in
  the reference currency and the historical `import` default (services and
  supplier-managed articles excepted); its downgrade restores exactly those
  rows.

### Removed

- `docs/internal/` (work plan, audits, chantier documents) left this public
  repository for the private `Natimai-Solutions/internal-docs`, with its
  history; it is cloned into `docs/internal/`, now ignored by git. This
  project's documents are under `ecommerce/` there (`audits/`, `chantiers/`).
- The in-app notification tables (`notifications`, `user_notifications`,
  migration `f4b5c6d7e8f9`): no route, no screen, nothing wrote them; only
  the account export read them. The migration refuses to drop them if they
  hold rows.
- The « Order and payment » e-mail switch of the account preferences
  (`user_preferences.notification_email_enabled`, migration `c1d2e3f4a5b6`):
  no sending ever read it. These e-mails are transactional and always sent;
  the preferences now say so.
- Generic CRUD routes no frontend calls: analytics (products, sales, users),
  partners, stock movements (`/inventory/stock-movements`) and user
  notifications (`/notification/users/…`). Their models and tables stay: stock
  movements are still written by checkout and the admin inventory screen,
  and account deletion still purges notifications. `group_security` stays
  (superuser-only), as the base of the future fine-grained roles.

### Fixed

- Import modes: a route to the customer (pickup, delivery) left with a
  service level was taken for an import route. An in-store pickup marked
  « rapide » and first by priority priced the product page with no freight
  (« Prix en livraison retrait en boutique »), while the catalogue and the
  cart billed the plane. Import routes are
  now the active routes with a service level that do not reach the
  customer, one per level, in one order for the product page, the catalogue
  and the cart. Saving a service level on a route to the customer is refused
  (`shipping_route.import_mode_on_last_leg`), and the route form no longer
  offers it there. An in-store pickup at the customs warehouse no longer
  needs a mode, and the checkout bills it as the last leg it is instead of
  leaving it out as « already in the price ». A migration clears the service
  level left on such routes; where a pickup route was the default import
  route, the catalogue prices follow at the nightly refresh (or
  `POST /api/v1/suppliers/admin/refresh-prices`).
- Deploy workflow (`scripts/release/deploy.sh`): migrations ran
  `docker compose run --no-build`, a flag `run` does not have, so every
  deploy stopped at the migration step.
- Cart: the « Import mode » select showed for a cart whose articles are not
  priced on it (an article of the shop's warehouse or of a domestic supplier,
  a fixed price, a service). Every cart line carries a mode (the default
  route's), so the storefront could not tell. Each line of a cart now says
  whether its price follows the import mode (`CartItemDetail.import_priced`,
  the effective pricing mode is `import`); the select shows only when one
  line does, and the current mode is read from those lines only.
- Dialogs: on a short screen, a long form (the address asked at a checkout
  without account) could scroll its « Save / Cancel » buttons out of reach.
  The actions of an `app-dialog` stay pinned at the bottom of the card.
- AI review: a draft already settled elsewhere (from the brand or product
  form, or in another tab) stayed in a stale « To review » list, and
  rejecting it only answered « This draft was already reviewed or
  replaced. » with no way out. On `ai.draft.closed` the review page now says
  so once, drops the draft from the list and refreshes the counter; the
  form panels treat a reject of a settled draft as done.
- AI writing panel of the brand form: hints, the cost line and the
  « generating » text were glued to the fields and to the button (`.admin-hint`
  cancels the gutter margins and adds its own 20px). The panel is a flex
  column with explicit gaps; the busy text sits beside the button with a
  spinner; the same inline texts elsewhere use `text-caption text-subtle`.
- Rich texts: level-2 and level-3 headings were Quasar's display sizes
  (3.75rem for an `h2`), giant beside the paragraphs, in the admin editor
  and in the storefront's product and brand descriptions. They now have
  sizes proportionate to the body text.
- Start-up checklist: an item « to confirm » (transport insurance rate at 0,
  clearance place without a fee per declaration) could not be settled. It
  now has an « Intended » button (`POST /admin/setup-checklist/{key}/confirm`):
  the confirmation holds for the values confirmed (rate, list of places,
  stored as `setup_confirmed.<key>` in `system_settings`) and the item asks
  again when they change. New error code `setup_checklist.not_confirmable`.
- Places: the fee per customs declaration (`customs_declaration_fee`) had no
  field in the back office. The place form shows it when « Customs
  clearance » is on; blank = not set, 0 = none on purpose.
- AI writing: a draft (product by product) and a batch submission failed at
  once in the worker (`ai_generate_task() got an unexpected keyword argument
  '_max_tries'`). arq 0.28 has no `_max_tries` enqueue option and hands
  unknown keywords to the task. The option is dropped; the AI tasks already
  run once (`max_tries=1` where the worker registers them). The manual
  supplier and price jobs passed it too, swallowed by their `**_kwargs`.
  The test double of the queue now takes exactly arq's options and checks
  every job against the signature of the registered task.
- Storefront: the server render no longer sends the template's « Ecommerce
  Frontend » title and English description (« A ecommerce frontend for
  fastapi-ecommerce API ») next to the page's own, where search engines and
  link previews could read them. A page that sets none gets the shop name and
  the storefront description.
- Storefront: opening a brand page or a configuration page from another one
  no longer shows the previous brand (logo, texts, products) or configuration
  for a second or two before switching; a placeholder shows while it loads.
  The same page reloading for another language, or for a customer who signs
  in, stays on screen meanwhile.
- AI writing: accepting only part of a translation draft no longer marks the whole English entry as up to date: until every French text has been reviewed, the entry keeps its previous stamp and stays « to update ».
- AI writing: a batch draft now compares against the texts it was sent with: a manual edit made while the batch ran causes a conflict when the draft is accepted, instead of being silently overwritten.
- AI writing: a failed, refused or empty generation no longer replaces the draft awaiting review, for translations and product sheets alike.
- AI writing: one-by-one generations left queued or running by a dead worker are closed after 30 minutes, which releases their budget reservation and makes their product available to batches again.
- AI writing: Claude responses are read after their stop reason: a truncated or refused answer is reported as such, the server-side fallback's answer is kept, and every call is priced from its real usage.
- AI writing: sending a batch is never retried. If the upload times out, its estimate is counted as spent and the operator is alerted, because Anthropic may have received it.
- AI writing: the English storefront no longer shows French SEO texts when a product has no English SEO translation; it uses the translated name and summary instead.
- AI writing: a field's own AI button now reviews only a draft of its own fields. Before, accepting a whole-form draft there left the other accepted texts stale in the form, and the next manual save overwrote them.
- AI writing: the AI help asks to save first while the form has unsaved changes, so an accepted draft no longer silently replaces text you typed and did not save.
- AI writing: an alternative-text request, or a field's own button, no longer silently replaces an open draft (or its translation) that covers other fields: the server refuses it (`ai.draft.other_pending`) and the admin says why.
- AI writing: legal pages (terms of sale, legal notice, privacy) are never translated by the AI: refused at request, preview, batch and accept, and the translate button is hidden.
- AI writing: the texts of a form sent for AI advice no longer stay in clear in the AI journal when the run fails, is cancelled, cannot be queued or crashes.
- AI writing: a queue outage while requesting an AI draft now returns 503 `ai.queue_failed` instead of crashing.
- Storefront server render answers a real HTTP 404 (it answered 200) for
  unknown addresses and for a missing or unpublished product, brand page,
  configuration or article, and for a blog list page past the last one
  (`?page=` capped at 1000); `markNotFoundIf` in `src/ssr/requestScope.ts`.
  The router keeps a URL anchor instead of scrolling to the top.
- Back office: section headings ignored Quasar's spacing helpers, so
  « Public » in the homepage section dialog was glued to the field above.
- Media library: the recommended logo format no longer offers SVG, which it
  refuses; a typed alt text is cleared only once it was sent with an image.
- Demo seed: `variants_optional` follows the fixture (off by default).
- A homepage selection « products of a brand » follows a merge of its brand
  sheet, and deleting a sheet a selection uses is refused (409
  `brand.in_use`): the selection emptied itself without a word.
- Product page: the browser no longer reloads the product the server just
  rendered (the server's second load consumed the « from the server » flag).
- A visitor's quote issued without its e-mail (not asked, or failed) reaches
  the visitor by e-mail with the link to the conversation; the message no
  longer points a visitor to « My account ».
- Messaging: a held conversation goes back to the queue N days after the
  first customer message left unanswered — writing again (« any news? »)
  no longer pushes the release back.
- Messaging hours ending before they start (« 17:00 » to « 08:00 ») fall
  back to 08:00–17:00: no business hour counted, so reminders, the release
  and « open now » stood still. The storefront reads the hours again after
  five minutes instead of keeping the first answer for the whole visit.
- Brand page: loaded again when the language changes (it was kept by its
  path only), and the browser loads it itself instead of the page's
  prefetch.
- Brands: the number of products on the storefront (strip, sitemap, brand
  page) counts what the catalogue shows only; the brand filter lists the
  products the facet counts under that name (a product not linked yet was
  missing); saving the aliases of a sheet leaves the spellings another sheet
  holds, and their products, alone.
- Media library: an image used by a homepage tile or a brand logo can no
  longer be deleted (409 `media.in_use`, listing them).
- Page titles of the form « … | Natimai » showed their first part only
  (vue-i18n read the `|` as a plural separator); the product page title
  and description are server-rendered (they stayed « Produit »); a closed
  announcement is remembered in a cookie the server render reads, so it no
  longer shows for a moment on every page load.
- A quote issued without its e-mail (or whose e-mail failed) still sends
  the messaging « a reply is waiting » notice; the automatic release counts
  from the customer's last message (a holder answering all week lost the
  conversation); with the messaging module off, issuing a quote, commenting
  it or deciding a price-group request no longer writes in the messaging.
- Review of the chantier accueil et messagerie: a stored homepage section
  that no longer passes validation (a language removed from the offered
  ones, a rollback) is read leniently or left out, instead of a 500 on the
  homepage and the admin screen; a product removed from the wishlist left
  the homepage section; « best sellers » counts a variant's sales for its
  product and ignores abandoned payments; « buy again » shows the product
  of a variant bought; « buy again » and « order in progress » ignore
  cancelled and unpaid orders, and the amount shows in the order's currency; a team
  member can open the security screen to set up 2FA, lands on the first
  screen whose module is on (a redirect loop when messaging was off) and
  reads an order's transport legs; the back-office rights are read again
  after a new sign-in; a conversation moved to a channel its holder does
  not work on goes back to that channel's queue, and so do those a team
  member holds when their role changes or their account is deactivated; a resolved conversation
  reopened and resolved again gets a new notice before its deletion; a
  hidden brand keeps its products (the hourly pass created a duplicate),
  a renamed one keeps its former name as an alias, renaming onto another
  sheet's name is refused, a merge moves the homepage tiles, and the hourly
  pass always links the products without a brand first; the catalogue
  filter on a brand is exact (« HP » no longer lists « HPE »; % and _ are
  text); the morning digest links open the messaging (hash routes); the
  announcement is hidden on every payment page; the homepage SEO and
  section errors use the catalogue's message.
- Adding a product to the wishlist, or removing it, answered 500
  (MissingGreenlet: the list read after the commit had expired) although
  the change was saved.
- The « Write to us » header link of a signed-in customer kept the contact
  page address from the anonymous server render; it now switches after
  mount.
- Back-office messaging actions read the signed-in member after the commit
  (an expired object): the channels are read before it.
- *Site homepage*: the warning « several heroes are live at once » was never
  shown (its container only appeared with another message).
- Homepage product cards follow the signed-in customer's price group: the
  server render is anonymous, so the products are fetched again once a
  customer is signed in, and again after signing out.
- Relecture du 17/11/2026 of the November changes (five independent reviews):
  - « Payer » is no longer offered online once instalments were received on
    the part due (the amount offered was refused by the initiation); the page
    says « not payable online » instead of « fully paid » for a cancelled
    order or one under review.
  - The order line records the import mode it is really priced on; « price
    unavailable » follows the caller's language.
  - Invoices, credit notes, quotes, the FEC and the CSV export are dated on
    the shop's clock, like their number (« FA-2026-… » was dated 01/01/2027,
    and every afternoon at Tahiti printed the next day).
  - A background task stopped by its timeout or by the worker is journaled as
    failed and alerts; a task alternating success and failure alerts at most
    once an hour.
  - Payment events follow the order lifecycle (an infected document on a
    delivered order made it payable again; a replayed partial refund reopened
    a refunded one). « PaymentReview » can go back to « à payer ».
  - The next departure of a recurring one opens with a cut-off in the future
    and a single « (suivant) » suffix; shortages and unpaid orders of an
    automatic close are logged.
  - `deploy.sh`: the rollback also runs when `docker compose up` itself fails
    (an API that does not start), a deployed shop whose database is stopped is
    not migrated without a dump, the dump is owner-readable only, and a first
    deployment no longer ends in error on the dump rotation.
  - Supplier units of a partially refunded or backordered order stay held;
    a refunded gift card whose credit was entirely spent is deactivated.
  - `has_password` is filled for existing accounts where it can be deduced
    (migration `f2a3b4c5d6e7`).
  - Storefront: a variant shows and carries its own import-mode prices (the
    cart line showed the parent's); the checkout says when the delivery modes
    could not be loaded and offers to retry instead of a dead end. Admin: the
    dates of a departure no longer move forward a day at each save for a
    browser east of the shop.
- Checkout by card or PayPal answered 500 on an order already committed: the
  response and the log read rows expired by the second commit (or by the
  rollback when the provider failed). The values are read once before the
  provider call (relecture du 17/11/2026 ; introduced with the deferred
  provider call, never released).
- Checkout: the card / PayPal provider is called once the order is committed,
  no longer inside the transaction that holds the stock rows locked (a slow
  provider, up to 30 s, made every other checkout of the same products wait;
  a failed commit left a payment form open at the provider). If the provider
  fails at that point the order stays placed (`payment_start_failed`) and the
  storefront opens its payment page to try again.
- Back office, order page: an order without a shipping leg yet (unpaid, or
  placed before the logistics phase) showed « Commande introuvable » since
  the API messages were translated — the page recognised the empty journey
  by its French message. It now reads the 404 (code `order.journey.empty`).
  A refused status change says why in words instead of quoting status codes.
- The worker watches the outbox every ten minutes: an event waiting for more
  than 15 minutes (a stopped poller) alerts the shop, once an hour.
- Deployment: the database is dumped before the migrations
  (`backups/pre_deploy_*.dump`), and a version whose health check fails is
  replaced by the previous one (`.deployed_tag`, `AUTO_ROLLBACK=false` to
  keep it) — it stayed in service.
- A grouped departure past its cut-off closes on its own when its threshold
  is reached (the next one of a recurring departure opens); one below its
  threshold stays open and the shop is alerted once. Only the admin closed
  them: meanwhile new orders were attached to no departure.
- The checkout refuses an order without a delivery mode when one is offered
  for the address (`checkout.delivery_type.required`): when the storefront
  failed to load the modes, the order left with none and no last leg billed.
- Outbox: a handler given up after its retries is now kept in the database
  (`outbox_handler_failures`, migration `c9d0e1f2a3b4`) — its event was
  `DONE` and only a log line said the delivery never happened. « État du
  système » lists them, with « Rejouer ». The CRUD writes no longer publish
  events no handler reads (all of them did: a supplier sync queued one event
  per product ahead of the payment ones), and a nightly purge clears the
  delivered outbox events (30 days), the replayed failures (90 days), the
  e-mail bodies (90 days) and rows (1 year), and the supplier sync logs
  (90 days).
- Order statuses follow a lifecycle: a cancelled or refunded order is closed,
  and an order paid or on its way no longer goes back to « awaiting
  payment » (`order.status.transition_refused`, 409); a fulfilment step back
  stays possible. The back office asks for confirmation (and an optional
  reason) before changing an order's status, and before moving a departure to
  its next step, which moves all its orders and e-mails each customer.
- Invoice and credit-note numbers take the fiscal year on the shop's clock
  (`SHOP_TIMEZONE`): issued in UTC, a document of 31 December after 14:00 at
  Tahiti took the next year's number. The departure reminders and cut-off
  days follow `SHOP_TIMEZONE` too.
- One checkout per cart: the cart row is locked until the order commits, so
  two submissions at once (double click, two tabs, a retry) no longer create
  two orders (`cart.already_checked_out`, 409).
- A product whose cost is in a currency with no rate in force is no longer
  sellable (`currency_rate_missing` blocker): its page and the cart answered
  500, and one such article failed a whole list. An uncomputable price is a
  409 `product.price_unavailable`, never a 500.
- Checkout errors speak the customer's language: the codes raised with an
  English, technical message (« Cart is empty », « Insufficient stock for
  product <uuid> ») have a French message, the French ones an English one;
  a stock refusal names the article and what is left, and links to the cart.
- **The import freight is billed.** The product page showed the price of the
  chosen import mode, freight included, while the catalogue, the cart and the
  order priced with no route — no freight — and the checkout skipped the
  import leg as « already in the price »: the freight (and the customs,
  margin and tax computed on it) was billed nowhere, and the cost price
  ignored it too. A price asked without a route is now computed on the
  **default import route**; a cart line and an order line carry the mode
  their price is computed on (`import_service_level`, migration
  `a7b8c9d0e1f2`); the product page passes the mode it shows, and the cart
  lets the customer switch the whole cart to another mode
  (`GET /cart/import-modes`). The cached catalogue prices are refreshed when
  an import route changes. **Prices of imported articles rise by the default
  freight at the first refresh after deployment.**
- An unpaid order can be paid again: `GET /orders/me/{id}` says what is
  payable now (`pay_now_kind`, `pay_now_amount`); the order page shows
  « Payer », the payment-return page « Réessayer le paiement » (it sent back
  to an emptied cart), and the « payment refused » e-mail links to it.
- « Demander un devis » in the cart: the request, its admin screen, the PDF
  and the e-mail existed, nothing in the storefront reached them.
- Backups: the shipped crontab set `BACKUP_REMOTE`, which `backup.sh` does
  not read — nothing left the server; it now sets `OFFSITE_RCLONE_REMOTE`
  and the documented directory. `STORAGE_RCLONE_SOURCE` backs up the bucket
  when files are stored in S3 (the local volume is then empty, and the
  script says so), and a successful run leaves `backups/last_success` and
  calls `BACKUP_HEARTBEAT_URL`.
- Review of the November 2026 audit fixes — low-severity points:
  - money: the balance of a deposit order cannot be paid with a method dearer
    than the one billed (S9); a gift card is issued for what its line cost
    when sold below its face value (S3); a refund that cannot take back
    points already spent alerts the shop (S6); a group price typed with cents
    is rounded like every price; a provider notification of success without
    amount or currency goes to review;
  - orders: cancelling an order (admin included) closes its card / PayPal
    payments still pending; deleting an order releases its reservations;
  - hardening: the two-factor endpoints are limited per account as well as
    per address; an IP literal on `OUTBOUND_WEBHOOK_ALLOWED_HOSTS` is not a
    webhook host; errors logged by the HTTP retries and Icecat no longer
    quote the API key; the decompressed XLSX cap goes from 300 to 120 Mo; an
    unreachable antivirus refuses the import with a message (it was a 500);
  - outbox: an event left RUNNING counts as an attempt and is abandoned at
    `MAX_ATTEMPTS`; the credit note of a refunded deposit no longer waits
    for an invoice that is not coming;
  - storefront: one catalogue search for `?page=N` (page 1 flashed); one
    refresh at the OAuth return; « Mes commandes » reads every invoice, not
    the 50 latest; the « show password » control is a button (keyboard,
    name); `srcset` on the category tiles and the first catalogue images
    loaded eagerly;
  - admin: departure dates saved on the shop's clock; « server unreachable »
    instead of axios' own words; the last hard-coded French notices are
    translated; the icon-button guard also covers dropdowns, FABs and
    clickable icons.
- Review of the November 2026 audit fixes — storefront: the « could not add
  to cart » message is a toast at the bottom of the screen on every page
  with product cards (catalogue, related products, wishlist, comparison; U8
  only covered the home page) and closes by itself; the mobile filter sheet
  closes when the screen becomes wide (the page stayed locked, U6); the
  search suggestions reopen after Escape when typing or pressing ↓, and
  « all results » is an option reachable with the arrows (U7); a slower load
  of a product left meanwhile no longer clears the variant selected on the
  current one.
- Review of the November 2026 audit fixes — sessions and hardening: an
  administrator signs in from the back office only (the refresh alone was
  checked), and `ADMIN_FRONTEND_HOST` defaults to `https://admin.<DOMAIN>`
  outside local (the check was off until the variable was set, S2); wrong
  authenticator codes now lock the second factor for
  `LOGIN_LOCKOUT_MINUTES` (the right password cleared the counter before the
  code was checked, S11); the promo-code limit of the checkout quote is
  counted atomically and only for guesses — a code refused for the cart
  (minimum not reached…) no longer locks the customer out (S7);
  `POST /users/me/2fa/setup` is rate-limited; the Slack notification webhook
  goes through the same allow-list and public-address guard as the outbound
  webhook; the FEC export neutralises formulas; the SSRF guard refuses the
  shared address space (100.64.0.0/10).
- Review of the November 2026 audit fixes — stock, cancellation and refunds:
  money that arrives after an order's reservation was given back (sweep,
  refused attempt, late notification) takes the stock again before
  confirming it, and alerts when the goods are gone (B2 was fixed on
  `/payments/initiate` only); a receipt at the counter is refused for a
  cancelled order or one whose stock is gone; two attempts started together
  no longer reserve twice; a refusal no longer revives a cancelled order nor
  an order another payment secured; « awaiting validation » on a balance no
  longer sends a shipped order back to « awaiting payment »; a validated
  manual payment cannot be rejected; two cancellations at once give the promo
  code back once; `PUT /orders/{id}` changes the status through the one
  status service.
- A refund recorded « pending » (PayZen, done in its back office) can now be
  confirmed from the order (`POST /admin/payments/{id}/refunds/confirm`):
  nothing completed it before, so no credit note was issued, the order kept
  its status and the gift cards and points were never taken back (S6).
- Guest-checkout accounts (unverified address) are no longer sent the
  abandoned-cart reminder (S8).
- Review of the November 2026 audit fixes — defects the fixes themselves
  introduced: the account's cart is read back at sign-in (signing out emptied
  the device and the first article added then replaced the server cart; the
  merge also runs once when the boot and the OAuth return both ask);
  `ADMIN_ALLOWED_IPS` now applies to the optional-auth routes too (the generic
  CRUD skipped it), accepts commas and stops the start on a typo; the ARQ
  worker and the outbox poller get the raw `REDIS_PASSWORD` (a password with
  `+`, `/` or `=` locked them out); `GET /payments/status/{id}` answers 404
  to a non-ASCII token (it was a 500) and the token expires after 7 days; a
  malformed webhook URL is refused instead of crashing the departure
  reminders; the address form applies an autofilled country (it stayed on
  PF); the PayPal return no longer starts polling after the page is left.
- Security (audit 2026-11, S1): outside `ENVIRONMENT=local` the API refuses
  to start when `SECRET_KEY`, `POSTGRES_PASSWORD` or
  `FIRST_SUPERUSER_PASSWORD` still holds a `changeme-…` placeholder of
  `.env.example` (only `changethis` was rejected).
- Security (S4): the refresh token carries the user's security stamp and
  `POST /login/refresh-token` refuses it once the stamp changed; disabling or
  resetting the 2FA also revokes the stored sessions. A stolen session no
  longer survives 30 days. Users signed in before this release sign in again.
- Security (S7): `GET /cart/me/checkout-quote` counts the refused promo codes
  per customer (10 per 10 minutes); past that the code is not looked up and
  the quote says to retry later, so it no longer serves as an oracle to guess
  codes. A customer re-pricing a valid code is never throttled.
- Money (audit 2026-11, S3): a gift card is always sold at its reference
  price — no promo code, group price or promotion applies to it (a card
  bought 20 % off was still issued at face value, i.e. free store credit).
- Money (S6): a full refund cancels the order's unused gift cards and takes
  back the store credit of the redeemed ones, within the holder's balance;
  what was already spent, and the cards of a partially refunded order, are
  reported to the admin (log + `ALERT_WEBHOOK_URL`).
- Stock (audit 2026-11, B1): every move of an order to « Cancelled » (the
  admin's included, not only the customer's) releases its pending stock
  reservations and gives the promo-code use back, once
  (`release_cancelled_order_holds`, called by `set_order_status`).
- Stock (B2): a new payment attempt on an order whose reservations were
  released (refused card, reservation sweep) takes the same quantities again
  under the stock locks, or is refused with `payment.order.out_of_stock`
  (409). Paid later, such an order used to be sold with no stock behind it.
  The sweep now also covers « PaymentFailed » orders.
- Payments (B3): with `PAYZEN_MANUAL_VALIDATION`, the `AUTHORISED`
  notification publishes `payment.authorized`; the order moves to « Paid »
  (« DepositPaid ») so the sweep keeps its stock and it reaches the step that
  captures it. Stock confirmation, invoice and gift cards still wait for the
  capture.
- Stock (B5): a released reservation is credited back to `supplier_quantity`
  for every product the checkout took it from, manual products with a
  `supplier_name` included (they lost it for good).
- Orders (B6): a settled payment moves an order to « Paid » only from a
  status before payment; the capture at « InTransit » no longer sends it back.
- Stock (B7): the reservation sweep filters and orders its batch in SQL, so
  orders it must skip no longer fill every batch.
- Payments (audit 2026-11, S9): `POST /payments/initiate` refuses
  (`payment.method.fee_mismatch`, 409) a method other than the checkout's
  whose fee differs from the one billed on the order — quoting with a free
  method and paying with a charged one skipped its fee.
- Security (audit 2026-11, S5): with `ADMIN_2FA_REQUIRED`, a superuser who
  has not enrolled is refused (`auth.totp.enrollment_required`) by
  `get_current_user` itself, on every route — the routes checking
  `is_superuser` by hand and `BaseRouter` granted admin powers, and the
  internal fields were revealed before the check. `GET /users/me` and the
  enrolment endpoints use the new `CurrentUserEnrolling`.
- Security (audit 2026-11, S2): new `ADMIN_FRONTEND_HOST`. A superuser's
  refresh token is only exchanged from that origin
  (`login.refresh_token.admin_origin`, 403, nothing revoked): the storefront
  and the admin share the API and its cookie, so an XSS on the storefront
  could mint an admin access token. **Set it in production** (warned when
  missing outside `local`).
- Stock (audit 2026-11, B4): the live supplier check at checkout, the
  inventory sync and the catalogue sync no longer write the supplier's raw
  count into `supplier_quantity`: they subtract the units our open orders
  took (pending reservations, and paid orders not yet ordered from the
  supplier). At checkout the live answer is settled again under the stock
  locks, so a concurrent reservation is counted.
- Security (audit 2026-11, S11): the login lockout is per (account,
  address): five wrong passwords lock that address out of the account for
  15 minutes, the owner still signs in from elsewhere — anyone could lock
  any account, an administrator's included, indefinitely. A new
  `LOGIN_ACCOUNT_LOCKOUT_MAX_FAILURES` (50 consecutive failures, any
  address) locks the account itself against a distributed brute force; a
  password reset lifts it.
- Security (S5, end): enrolling an administrator's 2FA needs a one-time
  code e-mailed to the account by `POST /users/me/2fa/setup` (8 digits,
  15 minutes, 5 tries), sent with the authenticator's code to `/confirm`
  (`email_code`). A stolen password alone no longer enrols the thief's
  authenticator. Admin → Sécurité asks for it.
- Storefront (audit 2026-11, F1): each server render runs in its own
  `AsyncLocalStorage` scope (`src-ssr/middlewares/render.ts`); the API
  language, the formatting context (`setFormatContextResolver` in
  `@app/utils`) and the i18n composer of the store messages are read from
  it. Concurrent French and English renders shared them as module
  variables: wrong `Accept-Language`, wrong date format, hydration
  mismatches.
- Storefront (audit 2026-11, F2): only the latest request writes on the
  product page, the catalogue search and the checkout quote. An older answer
  arriving last showed another product (and an endless skeleton), results of
  an earlier query, or wrong amounts on « Payer X ».
- Storefront (U2): the catalogue, the product page and the cart show the
  API's message (`{ error: { message } }`) or a translated fallback, never
  axios' « Request failed with status code 503 ».
- Storefront: signing out forgets the cart on this device (the account's
  server cart is kept); on a shared computer the next person saw it.
- Storefront (audit 2026-11, U3–U7): on mobile the checkout recap folds
  behind a one-line total; « Payer » says what is still missing; the
  address form takes the browser's autofill (`autocomplete`, no field
  waiting for another); the mobile filter panel is a modal dialog (focus
  trapped, Escape, no scroll behind); the search suggestions are a keyboard
  combobox (arrows, Enter, `aria-activedescendant`).
- Admin: the 57 icon-only buttons have an `aria-label` (their tooltip was
  the only name); `shared/ui/src/a11y-guard.test.ts` refuses an icon
  `q-btn` without one in both apps.
- Storefront: shop images get a `srcset` of their WebP widths (480 / 960 /
  1600 px, derived from the stored URL) and `sizes`; the product page's
  main photo is `fetchpriority="high"`.
- Security (audit 2026-11, S10): admin CSV exports neutralise any text
  cell starting with `= + - @`, tab or carriage return (leading apostrophe);
  numbers stay numbers.
- Security (S8): abandoned-cart reminders go to accounts only. A visitor's
  e-mail was never confirmed, so anyone could make the shop mail any
  address; their carts are stamped and counted as `skipped_unverified`.
- Security hardening (audit 2026-11, low severity): rate limit and a single
  error on the 2FA endpoints; recovery codes hashed with HMAC; erasing an
  OAuth-only account needs a sign-in of the last 15 minutes; a password
  change voids a pending reset link; `/payments/me/{id}/confirm` never
  captures a cancelled or refunded payment; PayZen IPN currency required
  and compared; admin refunds and « one code per customer » under a row
  lock; cart lines capped at 999; outbound webhook and supplier feed reach
  public addresses only, checked at connection time (no DNS rebinding);
  Icecat key out of the logs; supplier files scanned by ClamAV and zip bombs
  refused; public reviews and wishlists without account ids; stock alerts
  of a signed-in customer go to their own address; `ADMIN_ALLOWED_IPS`
  enforced by the API on every superuser request; CI with read-only
  `permissions`, third-party actions pinned by SHA, the gist secret limited
  to the badge steps, no CI bypass for a production deploy; optional Redis
  `requirepass` (`REDIS_PASSWORD`).
- Backend robustness (audit 2026-11): the outbox puts back to PENDING an
  event a dead poller left RUNNING, and gives up after `MAX_ATTEMPTS` with an
  alert (it retried forever); the tracking link of the checkout runs in a
  savepoint (a failure no longer turns the checkout into a 500); the
  balance request is stamped only once its e-mail is out (retried
  otherwise); a refund that overtakes the invoice of a captured order waits
  for it instead of losing its credit note; a missing order in a payment
  event is logged instead of failing the handler.
- Storefront bugs (audit 2026-11): the shop's time zone applies in the
  browser after the server render; every catalogue filter (price,
  specifications, page) is in the URL — the price filter no longer survives
  unseen; the checkout prices its quote again after `cart.price.changed`;
  a card form whose PayZen script failed can be loaded again (the order was
  placed and the cart emptied with nothing to click); ordering an accepted
  quote adopts the server cart at the quote's prices (it was mirrored back
  at catalogue prices); the order page fetches its own invoice
  (`/invoices/me/by-order/{id}`) instead of searching the 50 latest; the
  payment return page reads the status signed out, with the signed token
  of the return URL (new `GET /payments/status/{id}?t=`,
  `payment_status_token` in the checkout and initiation responses).
- Admin bugs (audit 2026-11): a second « Enregistrer » after a failed
  step of a new product updates it instead of creating a duplicate (and the
  API's message is shown); a departure's order cutoff is typed on the shop's
  clock; the order page reloads after a status change.
- UX (audit 2026-11): the admin shows the API's error messages, never
  axios' « Request failed with status code … » (design-guard rule); the
  add-to-cart error of the home page is a fixed, announced toast near the
  action; the home page offers « Réessayer » when every API fails (endless
  skeleton before); gallery thumbnails are buttons in a real list; 44 px
  touch targets for « Mot de passe oublié ? » and « Comparer »; the product
  form of the admin is full screen on a phone with sticky actions; the
  product search field no longer forces a horizontal scroll; the last
  hard-coded admin strings are translated; legal pages say they are in
  French in another language, default text included.
- Prices (audit 2026-11): every price shown or billed — computed sale
  price, typed fixed price, group price, promotion, variant supplement — is
  rounded to the reference currency's unit (whole francs in XPF; cents in
  EUR) by `reference_price`; intermediate amounts keep their precision.
  11 600,37 F was shown 11 600 F and two of them billed 23 201 F. One
  `split_incl_tax(amount, rate, currency)` now splits « TTC → HT + TVA » for
  the invoice, the credit note and the margin (the margin rounded to the
  cent in XPF). Stored prices move by less than one franc at the next
  nightly price refresh (`refresh_sale_prices`), or at once from the admin.
- Security: the outbound webhook (departure reminders) only reaches the
  hosts of the new `OUTBOUND_WEBHOOK_ALLOWED_HOSTS` (default: Make, Zapier,
  Slack, IFTTT, Discord); the request is rebuilt on the allow-list entry,
  and the public-address check stays. Extend the list for another service.
- Storefront (U1): the mobile menu button announced `$t('layout.menu')`
  literally to screen readers; the design guard now rejects a static
  attribute containing `$t(`.
- Admin → Paiements: the status tag was always grey (a payment status name
  was read as a colour); settled payments, payments to capture or validate
  and failed payments now show their tone.
- Admin: four borders and backgrounds used tokens that do not exist
  (`--n-border`, `--n-surface-2`) and fell back to a fixed grey, or drew no
  border at all (content language tabs, product link kind): they use
  `--n-line` and `--n-tile`.
- Images: the Alpine / Debian security upgrade layer is rebuilt every day.
  The GitHub Actions layer cache kept serving an old `apk upgrade` layer as
  long as the base image did not change, so the admin image shipped
  libexpat 2.9.0 (CVE-2026-117610, CVE-2026-118370) while 2.10.0 was
  published, and Trivy failed. The three Dockerfiles take a
  `SECURITY_UPDATES_DATE` build argument (the UTC day) that `security.yml`,
  `deploy.yml` and `publish-api-image.yml` pass.
- Grouped departures: a draft or open departure is closed only through the
  assisted close (thresholds, live supplier stock, next recurring departure).
  `PATCH /admin/grouped-departures/{id}` with `status=closed` is refused
  (`grouped_departure.close_required`), the admin "next step" of an open
  departure runs the assisted close, and the edit form no longer offers
  "Clôturé" for it.
- Grouped departures: closing no longer unpublishes the departure, so its
  customers keep following it through `GET /grouped-departures/{id}` until it
  is distributed. The banner and the checkout still only pick open
  departures. Departures closed before this change stay unpublished until an
  admin publishes them again.
- Shipping: "Garder le groupage" on a lot's next leg now groups the next legs
  into a new consolidation on their common route (the finished legs stay in
  the old lot). Next legs on different routes continue individually, and the
  response says so.
- Payments: a purchase-order payment cannot be approved until an active,
  non-infected document is attached (`payment.document_missing`, 409).
- Unhealthy-container restart: past `MAX_RESTARTS_PER_HOUR`, the
  « intervention nécessaire » alert is posted once per container and hour,
  not every 5 minutes; an alert the webhook did not accept is tried again at
  the next run. The former `/etc/cron.d` line logged to
  `/var/log/ecommerce-autoheal.log`, which the deploy user cannot create:
  cron failed before running the script, without any alert.
- Delivery estimates: an article whose local stock (our main warehouse)
  covers the quantity no longer counts the import transit. The product page,
  the configurations, the cart and the checkout now share one rule
  (`lead_times`): local stock covers the quantity → the delivery mode's delay
  only; otherwise (no local stock, or a partial split) → the supplier's lead
  time + the import transit of the line's mode + the delivery mode. Before,
  local stock dropped the supplier lead time but still added the import
  transit, although such goods travel on no import route (the checkout
  reserves local stock first and tracks no upstream leg for it).
  - Product page: each import mode's `eta_days` is 0 for an article local
    stock covers, with `from_local_stock: true` in the shipping-modes
    response; a configuration whose required parts are all in local stock
    says it is already in our warehouse instead of showing a delay.
  - Checkout and shipping estimates: each delivery option carries
    `order_eta_days`, the whole order's estimate with that mode (its slowest
    line, allocated as the checkout reserves: local first, line after line),
    shown instead of the delivery mode's own delay. On the product page the
    estimate counts the import mode picked there (new optional
    `service_level` parameter of `/cart/estimate/product/{id}`).
  - An article priced `domestic` (it never crosses the customs border)
    counts its supplier's lead time but no import transit.
  - Cart: when local stock covers every imported line, the import-mode
    selector no longer shows each mode's transit and says the mode changes
    the price, not the delay. Prices still follow the import mode.
- Supplier purchase orders: the units the checkout served from the shop's own
  stock are no longer ordered again from the supplier. A line served
  entirely from local stock is left out of the purchase order, a split line
  orders only its supplier part; a line with no recorded split (older
  orders) still orders its full quantity.
- Grouped departures: the purchase order per SKU (« Bon de commande par
  SKU », screen and CSV), the shortage check at close, the minimum number of
  units and the expected quantities of the goods receipt (and the units of
  the margin dashboard) count only the units bought from the supplier, and
  an order served entirely from local stock is no longer attached to the
  next departure.
- E-mails: every amount is formatted for the reader's language (`15 000
  XPF`, `15,000 XPF`) through the renderer's `money` helper, which no
  template used (`15000.00 XPF`).
- Staff payment e-mail (`admin_payment_event`): no raw event code (the title
  says it), the payment method by its name (else its type, in the operator's
  language, keys `notify.method.<code>`), the reference only when it differs
  from the payment id, no transfer instructions under « Motif » for a new
  order (a refusal shows « Motif du refus », a validation « Commentaire »),
  and a link to the back-office page to act on.
- E-mail sender name: without `MAILGUN_FROM_NAME` / `EMAILS_FROM_NAME`, the
  shop name (back-office setting) instead of `PROJECT_NAME` (« FastAPI
  Ecommerce »).
- Image builds: the cached « apt/apk upgrade » layer is renewed every hour
  (`SECURITY_UPDATES_DATE` is now the UTC hour), not once a day. A Debian
  OpenSSL fix published during the day stayed out of the API image until the
  next day — the morning's layer was reused — and Trivy failed every PR in the
  meantime.
- Moving from one item to another on the same page no longer shows the
  previous one while the next loads:
  - catalogue: picking another category left the previous one's products,
    spec filters, manufacturers and counts under the new title for one or
    two requests;
  - product page: breadcrumb, tab title and wishlist heart of the previous
    product;
  - advice (`/conseils`): another type or page showed the previous list;
  - checkout: another address kept the previous one's delivery modes and
    amounts;
  - back office: messaging (previous conversation, also after an action
    answered late), grouped departures (previous departure's orders), AI
    review (previous draft), product form (previous product's
    characteristics).

### Security

- Storefront: DOMPurify raised to 3.5 (CVE-2026-144292, a
  `SAFE_FOR_TEMPLATES` bypass reported HIGH by the image scan).
- Back-office HTML is cleaned server-side at save time with nh3 (new
  dependency, `app/core/html_clean.py`), in addition to DOMPurify on the
  storefront: content pages, brand long texts, configuration descriptions,
  homepage rich text blocks and blog articles, translations included. Allowed:
  paragraphs, h2–h4, lists, emphasis, links (http, https, mailto, tel or a site
  path), media-library images with `srcset`, quotes, rules and tables.
  Scripts, event handlers, `style`, iframes and `javascript:`/`data:` URLs are
  removed; protocol-relative and backslash paths (`//host`, `/\host`) and
  values starting with a control character (`&#1;//host`) are refused like
  the browser reads them; new-tab links get `rel="noopener noreferrer"`.
  Cleaning alone never marks a stale translation as up to date. Existing rows
  are cleaned on their next save.
- Préparateur role: the costs of a grouped departure (freight, customs,
  other costs, supplier order amounts, the dashboard) stay with the
  administrator — the preparer neither reads nor sets them; the CSV export of
  orders (purchase costs, margins) is open to the roles that read orders,
  and the accountant records counter payments and asks for balances (both
  were refused to it, or open to every role). The accountant reads the
  transport legs of an order like the other roles.
- Public contact: the captcha is checked before the hourly ceiling (a robot
  without a captcha used it up for everyone), an address may send 3
  requests an hour, and a new request joins the open thread of its address
  only on the same channel, about nothing in particular, under the same
  name and details (anyone could write into a stranger's thread).
- Back-office team accounts (« service client », « commercial ») can no
  longer sign in through Google / Microsoft: that path skipped their
  two-factor authentication and network check (administrators were already
  refused).
- The team no longer receives the purchase costs and margins of an order
  (order detail API and screen); the order actions they cannot use are
  hidden.
- The homepage preview token leaves the address as soon as it is read (it
  stayed in the history and in error reports).
- A message attachment larger than 50 Mpx is refused from its header,
  before decoding (one up to 100 Mpx was decoded whole in memory).
- The link of a homepage section (call to action, reassurance pictogram)
  refuses `/\…`, read by browsers as another site's address, and control
  characters.
- A quote request made without an account is reached by its e-mail address
  only from an account whose address is proven (verified, not a guest
  session): a guest session opened for a visitor's address no longer lists,
  downloads or orders that visitor's quote, and the list of « my quotes »
  never matches another account's request by e-mail.
- The image secret scan (Trivy) reads `trivy-secret.yaml`: the Anthropic SDK's
  docstrings, which quote `{"type": "service_account"}`, are not taken for a
  Google key (allowed by path, only for that package).
- `terser` (build tooling, through Vite) updated to 5.51.4 for GHSA-6jpm-p5cq-9q44.
- `pnpm audit` ignores GHSA-fc5q-39xc-vjpf (`picomatch` ≤ 4.0.7, ReDoS) until
  a patched version exists: build tooling only, no fix published. To remove
  then (see the work plan, §9).
- An account linked to Google / Microsoft that also has a chosen password
  needs that password to be erased, a recent sign-in no longer stands for it
  (`users.has_password`, migration `e1f2a3b4c5d6`; unknown for the accounts
  older than the column, which keep the previous rule).

## [1.0.0] - 2026-10-28

### Added

- `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, issue and pull
  request templates, `CODEOWNERS`: the repository is ready to be worked on one
  part at a time.
- The API image is published on every push to `main`
  (`ghcr.io/natimai-solutions/natimai-ecommerce/api:main`,
  `.github/workflows/publish-api-image.yml`).
- `docker-compose.frontend-dev.yml` and `make dev-front`: work on the
  storefront or the admin without installing Python; the API runs from the
  published image, ClamAV stays off.
- `shared/README.md`; `backend/README.md` now explains how to run the API alone.

### Changed

- CI runs only the jobs whose files a pull request touches (`dorny/paths-filter`);
  everything still runs on `main`.
- `DEVELOPMENT.md` and `DEPLOYMENT.md` moved to `docs/`; the internal work plan
  moved to `docs/internal/`. The root `README.md` is now a map of the repository.
- Root `package.json` is named `natimai-ecommerce` and carries the repository
  metadata.

### Fixed

- The Security workflow, red on `main` since its creation: `trivy-action`
  pinned to an existing tag (`v0.36.0`), gitleaks run from its released binary
  (the GitHub action requires a paid licence for organisations), and two
  `pnpm audit` advisories closed with `pnpm.overrides` (`proxy-addr`,
  `source-map-js`). The three images now pass Trivy: Debian and Alpine
  security updates applied at build time, pip removed from the API image,
  npm and corepack removed from the storefront image.
- The back-office always reads back the tax settings and payment-provider
  switches it just saved: with several API workers, the one answering a page
  reload could still serve its settings snapshot for up to three seconds
  (the end-to-end suite caught it as a flaky test). Admin reads now bypass the
  snapshot; the storefront and checkout keep it.

## [0.0.1] - 2026-07-07

First tagged state of the platform: FastAPI API with ARQ workers and
transactional outbox, Quasar storefront (SSR) and back-office, supplier
synchronisation (Ingram Micro), Icecat enrichment, dynamic pricing with customs
and FX, PayZen and manual payments, legal invoicing, Docker Compose deployment
behind Caddy.

[Unreleased]: https://github.com/Natimai-Solutions/natimai-ecommerce/compare/v1.0.6...HEAD
[1.0.6]: https://github.com/Natimai-Solutions/natimai-ecommerce/compare/v1.0.5...v1.0.6
[1.0.5]: https://github.com/Natimai-Solutions/natimai-ecommerce/compare/v1.0.4...v1.0.5
[1.0.4]: https://github.com/Natimai-Solutions/natimai-ecommerce/compare/v1.0.3...v1.0.4
[1.0.3]: https://github.com/Natimai-Solutions/natimai-ecommerce/compare/v1.0.2...v1.0.3
[1.0.2]: https://github.com/Natimai-Solutions/natimai-ecommerce/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/Natimai-Solutions/natimai-ecommerce/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/Natimai-Solutions/natimai-ecommerce/compare/v0.0.1...v1.0.0
[0.0.1]: https://github.com/Natimai-Solutions/natimai-ecommerce/releases/tag/v0.0.1
