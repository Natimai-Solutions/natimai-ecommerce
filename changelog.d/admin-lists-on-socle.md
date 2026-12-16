### Changed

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

### Fixed

- `GET /admin/invoices`, `GET /invoices/me` and the group lists returned the
  length of the page as `count` instead of the number of matching rows.
- Lists sorted on a non-unique column (date, name) now break ties on the id:
  a row no longer appears on two pages, or on none, between two calls.
