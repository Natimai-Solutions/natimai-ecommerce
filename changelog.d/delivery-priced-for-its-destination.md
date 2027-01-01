### Added

- Checkout: an address no delivery mode serves, or without a delivery zone,
  says so and offers to complete the address or to ask for a quote; the quote
  request carries the address and its zone.
- Quotes: the delivery a quote prices (zone, mode, pickup point, or arranged by
  the shop) is chosen when it is issued, with the price of each mode proposed
  (`POST /admin/quote-requests/{id}/delivery-options`).
- Setup checklist: import routes whose freight is missing from the prices.
- Grouped departures: the supplier table shows the units of unpaid orders apart
  (`unpaid_quantity`), and `next_statuses` lists the steps a departure can be
  moved to.

### Changed

- Checkout: an order to a destination no mode serves is refused
  (`checkout.destination.not_served`, `checkout.address_zone.required`). A shop
  with no delivery mode at all still delivers free of charge, and services need
  no delivery.
- An accepted quote is ordered with the delivery it was made for
  (`quote.delivery_mismatch` otherwise); its fee is the whole delivery, customs
  declaration included. Quotes issued before this version keep their terms.
- Customs declaration fees: only the customs places where the order's own import
  routes land are billed, not those of every active route.
- An import route no longer accepts weight bands, a free-shipping threshold nor
  minimum, maximum or value-based fees, which its price never included.
- Grouped departures move one step at a time, forwards or back; a supplier order
  is recorded once the departure is closed.
- Address form: the delivery zone of a delivery address is required when its
  postal code is unknown.

### Removed

- `shipping_route_ids` and `shipping_preference` of the checkout request: the
  delivery is chosen with `delivery_type`.

### Fixed

- Grouped departures: the supplier table and its CSV count the units of paid
  orders only, as the reception does.
- "Order this quote" answered 500 once the cart was filled from the quote.
- Order recorded from a quote: its shipping breakdown adds up to the fee billed.
