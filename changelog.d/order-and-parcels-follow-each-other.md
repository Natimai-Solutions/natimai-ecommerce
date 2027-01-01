### Added

- Orders, « Expéditions »: an order and its parcels now follow each other.
  Delivering the last parcel moves the order to « Delivered », which dates
  the delivery and opens the returns; the customer gets one e-mail, the
  order's. The other way round, an order moved by hand or with its grouped
  departure closes the legs it has left behind (and a lot with nothing left
  in it); a delivery marked by mistake and undone is to be done again.

### Changed

- « Expéditions »: an unpaid order (payment in doubt included) is no longer
  listed, and its parcel can neither be grouped, handed over, moved on nor
  delivered (`shipping.tracking.order_unpaid`). A lot leaves without the
  parcels of its unpaid orders, which are taken out of it; the answers of
  `ship-all`, `advance-all` and `deliver-all` count them (`unpaid`).
- « Deliver » is accepted on the last leg only, once the goods have arrived
  (`shipping.deliver.not_last_leg`, `shipping.deliver.not_arrived`). An
  import lot could be « delivered », and its customers told so.
- Checkout no longer creates a lot for each order: the import legs are
  listed under « to group » and can travel with other orders'. A migration
  frees the legs of the orders in progress whose automatic lot was never used.
- The balance of a deposit order is also asked for at « Delivered », when
  « Received » was skipped (once, as before).

- The automatic capture of a card authorisation runs at the configured step
  **or a later one**: an order delivered without going through « In transit »
  kept an authorisation that then expired.

### Removed

- `GET /orders/me/{id}/tracking` and the signed tracking link no longer
  return the lots (`consolidations`, `consolidation_id`) nor the legs'
  `notes`: both are the shop's working texts.

### Fixed

- An order is followed on the import route its price was computed on. Paid
  « by sea », it could be followed « by air », the shortest path to the
  warehouse being taken whatever had been billed.
- The shipping notice of a supplier marks the leg of that supplier only, no
  longer the whole journey, delivery to the customer included.
- The reason of a leg's status change stays in its history; it used to be
  written in the leg's notes, which the customer read on their order.
- Closing a leg no longer takes back to « in progress » a next leg already
  handed over to its carrier.
