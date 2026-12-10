### Changed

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
