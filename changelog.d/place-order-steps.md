### Changed

- Back end, internal reorganisation; nothing changes for the shop, the back
  office or the API (same OpenAPI, same e-mails): the support e-mail of a
  quote request (rendering and sending) moves out of the cart router into
  `features/cart/services/quote_email.py`; the page quote route
  (`quote_direct.py`) no longer imports the cart router.
