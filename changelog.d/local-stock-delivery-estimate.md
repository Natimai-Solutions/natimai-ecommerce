### Fixed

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
