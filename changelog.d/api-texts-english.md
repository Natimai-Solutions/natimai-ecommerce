### Changed

- The API no longer answers in French where it still did. Validation
  messages of the settings, the shop's opening hours, manual specifications,
  price overrides, pricing parameters, related products, payment currencies
  and carrier tracking links, the refusal of a private address, and the
  messages a payment provider returns after a capture, a refund or a PayZen
  notification are in English, like the rest of the API. A test fails on a
  raised text written in French.
- Supplier orders record why they failed as an error code with its values
  (`error_code`, `error_details`, migration `ea3052b8c243`), next to the
  text. The back office translates the code and the status of the order
  instead of showing the server's text. New codes:
  `supplier.order.no_lines`, `supplier.order.no_integration`,
  `supplier.order.no_delivery_address`.
- Payment method types: the back office translates their name
  (`method.type_labels` in its own language files); the API's `type_label`
  is the English fallback.
- The descriptions of the supplier models in the OpenAPI schema are in
  English.

### Fixed

- The default instructions of an offline payment method (cheque, bank
  transfer, cash, purchase order) were always in French: they follow the
  language of the request, English included. Instructions typed by the shop
  are unchanged.
- Storefront: when the server gave no known error code, the cart could show
  the server's own text, and a failed "send me a code" showed a French
  sentence whatever the language. Both use the storefront's translations.
