### Changed

- Back end: one helper finds or creates an order, payment or shipping status,
  `get_or_create_status` (`features/base/status.py`), through each status
  CRUD's own lookup and `create_draft`. It replaces twelve helpers and four
  inline copies (checkout, order journey, back-office shipping, provider
  notifications and webhook pipeline, manual and document payments, counter
  receipts, card authorisation release, customer and admin cancellation,
  superseded payments, return refunds, shipment cancellation, payment
  handlers). The payment and shipping status catalogues move out of
  `features/initial_data.py` into `features/payment/statuses.py` and
  `features/shipping/statuses.py`; the seed and the flows build their rows
  from them, so a flow only names the status (name, or entity and code).
  What changes:
  - the tracking status `pending` created on the fly at checkout is named
    « En attente », like the seeded one and the back office's, no longer
    « Pending » (rows already in a database are not renamed; nothing reads a
    shipping status by its name, its code is the key);
  - the `Cancelled` payment status (given to the payments of a cancelled
    order) is now seeded at every deploy, with the description it was created
    with (« Order cancelled before any payment »);
  - the shipment cancellation (order cancelled, « Annuler l'expédition ») and
    the shipping status seed look up active rows only, like every other status
    lookup: a status an admin switched off is no longer handed out again, an
    active one is created beside it;
  - a payment or shipping status missing from its catalogue is never created
    (every flow names a catalogued one).
- The status tables still have no unique index on their key: two first
  creations of the same status at the same instant can insert it twice. The
  index, with a migration merging the duplicates, is a separate change.

### Fixed

- A status created on the fly was not the seeded one: payment statuses got
  « Auto-created by provider webhook: … », « Auto-created for manual payment
  workflow: … » or « Payment created at checkout… » as description; shipping
  statuses got sequence 0 (the status lists, ordered by sequence, showed them
  first), no colour or icon and « Auto-created status for … »; the lot's
  `cancelled` status had the leg's description. They are now created from the
  catalogue, `created_at` included (the order and shipment cancellation,
  superseded-payment, webhook and refund paths left it empty).
