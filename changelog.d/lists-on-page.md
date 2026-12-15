### Changed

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

### Fixed

- `GET /wishlist/public` returned the length of the page as `count` instead
  of the number of public wishlists.
- The addresses and wishlists a customer creates (and the default wishlist)
  had no creation date, so they could not be listed in order.
- `GET /wishlist/me` answers the customer's first list (the default one); a
  customer with several lists could get any of them.
