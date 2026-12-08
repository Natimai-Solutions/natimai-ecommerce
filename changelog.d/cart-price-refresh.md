### Changed

- Cart: a line no longer keeps the price of the day it was added until the
  checkout refuses it. Reading the cart (`GET /cart/me`, `GET /cart/guest`)
  prices each line again with the checkout's rule (customer price group,
  line import mode), updates the lines that moved in one short conditional
  write and lists them once in the new `price_changes` field of the cart
  (`product_id`, `product_name`, `previous_unit_price`,
  `current_unit_price`); the cart mirrors (`PUT /cart/items`,
  `PUT /cart/guest/items`) report a move on a line kept on the same mode.
  Lines of an issued quote keep their quoted price, articles on quote and
  articles no longer for sale are left as they were; the checkout still
  refuses a price that moves after the read (`cart.price.changed`).
- Storefront: on a visit (and at most once a minute) the cart checks its
  prices against the server, adopts the new ones, browser copy included,
  for an account and a visitor alike, and the cart page and the cart drawer
  show which prices went down or up, from what to what, until the customer
  closes the notice. The answers of the cart mirror and of the sign-in merge
  update the prices the same way.
