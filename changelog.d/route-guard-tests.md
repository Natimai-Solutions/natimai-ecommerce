### Security

- `/suppliers/{supplier_name}/…` routes: the supplier of the path was looked
  up before the caller was checked, so anyone, signed in or not, could ask for
  an unknown code and read the registered supplier codes in the 404. The
  router now checks the superuser first: an anonymous caller gets 401 and a
  customer 403 `auth.superuser.required`, before any database read.

### Changed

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

### Added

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

### Fixed

- The test against shadowed routes read `app.routes`, which no longer lists
  the API routes since FastAPI 0.162: it checked nothing. It now reads every
  route and found none shadowed.
