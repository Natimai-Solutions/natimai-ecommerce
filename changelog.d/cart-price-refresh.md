### Changed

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
