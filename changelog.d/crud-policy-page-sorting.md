### Changed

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

### Fixed

- An unknown `order_by` on a generic list answered 500 `internal.server_error`
  (the raw value went to the database); any column of the table was a valid
  sort, `hashed_password` included. It is now 400
  `query.order_by_not_allowed`, and only the router's sortable columns sort.
- `GET /product/`: an unknown `sort` was silently ignored; it is now 400
  `query.order_by_not_allowed`.
- `GET /order/` for a customer counted the orders of the page, not all of
  theirs: `count` is now the number of their orders.
- The count of a generic list no longer sorts the rows it counts.
