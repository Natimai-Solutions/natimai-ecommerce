### Changed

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
