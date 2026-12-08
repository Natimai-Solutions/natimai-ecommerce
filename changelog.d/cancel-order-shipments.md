### Added

- Shipping: a parcel of a cancelled or fully refunded order that was kept
  because it was already with a carrier (shipped, or in a shipped lot) can now
  be cancelled by hand once recovered or stopped: « Annuler l'expédition » on
  « Expéditions » (on the leg, in the lot's menu and in the journey) and on the
  order's « Transport » section, with a confirmation and an optional reason
  (`POST /admin/shipping/trackings/{id}/cancel`). The leg moves to « cancelled »
  and leaves its lot (a lot left without a parcel is cancelled), and its history
  records who did it (`cancelled_by_hand`). Refused for an order still running
  (`shipping.tracking.order_active`, 409) and for a delivered or finished leg
  (`shipping.tracking.finished`, 409); an already cancelled leg is a no-op. The
  customer is not e-mailed (the order's own e-mail told them).
- Shipping: « Expéditions » flags the legs of a cancelled or refunded order
  (« Commande : Annulée ») and the lots carrying such parcels.

### Fixed

- Orders: cancelling an order (from the back office or by the customer) now
  cancels its shipments that have not left. Their legs move to the new
  « cancelled » shipping status and leave their lot, a lot left empty is
  cancelled too, and each leg's history records it. They drop out of
  « Expéditions » (shown again under « Afficher les terminés ») and can no
  longer be shipped, delivered, advanced or added to a lot. A parcel already
  with a carrier is kept as it is, and the operator is alerted
  (`shipping.cancelled_order_in_transit`) to recover or stop it. Advancing
  such a parcel no longer reopens the next leg, which was cancelled. A
  migration does the same for the orders cancelled before this fix.
- Orders: a customer can no longer cancel an order from their account once
  one of its parcels has left (reason `shipped`).
- Orders: a full refund of an order that has not shipped does the same as a
  cancellation: its legs that have not left are cancelled and leave their
  lot, and a parcel already with a carrier is kept and the operator alerted
  (`shipping.refunded_order_in_transit`). Delivered legs stay (a refund after
  delivery is a return).
- Grouped departures: a cancelled or fully refunded order leaves its
  departure while it is draft or open, and is no longer counted in a
  departure's orders and total, nor reported as one of its unpaid orders at
  close.
- Shipping: a lot cancelled with its orders can no longer be shipped,
  delivered, advanced or filled (`shipping.consolidation.cancelled`, 409);
  « Ship all » / « Deliver all » skip a leg cancelled with its order while
  the lot is processed instead of failing halfway; advancing a leg reads it
  row-locked, so a cancellation committed meanwhile is never overwritten
  with « completed »; a customer cancellation re-checks the parcels under
  lock, so one shipped meanwhile keeps the order; terminal legs can no longer
  be selected to create a lot.
