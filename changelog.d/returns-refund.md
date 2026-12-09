### Added

- Returns (lot 4): the refund of a received return, by the accountant (role
  « Comptable ») or a superuser. `GET /admin/returns/{id}/refund-proposal`
  computes it server side: per line the invoiced net of the order line
  (promo-code and configuration discounts included) prorated on the units
  received, cumulatively over the order's returns so that a line fully back
  credits exactly its net; the outbound shipping, payment and deposit fees,
  once per order, given back by default for a withdrawal of the whole order
  (the accountant may include or leave them out); what the payments can still
  give back and how the refund would be spread; the error codes that would
  stop it. `POST /admin/returns/{id}/refund` takes a deduction per line
  (« décote », with its reason) and, for a defect or a delivery error, the
  customer's return postage reimbursed.
- The refund is spread over the order's payments: card and PayPal first
  (newest first), then the payments by transfer, cheque, cash or purchase
  order, then the store credit (credited back to the wallet, with a refund
  record and a credit note — a store-credit payment used to be refundable
  only by a manual grant, without any document). A payment by transfer,
  cheque or cash is refunded by a transfer the team makes to the IBAN the
  customer gave: the refund waits « pending », the accountant reads the IBAN
  (`GET /admin/returns/{id}/iban`, each reading audited) and confirms the
  transfer (`POST …/refunds/confirm-transfer`); the bank details are erased
  once the return is refunded.
- New return status `refund_pending` (money on its way: a transfer to make,
  a provider refund to confirm — `POST …/refunds/confirm` —, a failed refund
  to retry — `POST …/refunds/retry`, which refunds only the outstanding
  amount, to the order's payments again or, with `method: store_credit`, to
  the customer's wallet when a card or a PayPal account can no longer be
  refunded). A pending refund that never happened (checked at the provider
  or the bank) is marked failed with `POST …/refunds/{refund_id}/mark-failed`
  (`return.refund.not_pending` otherwise), then retried. A provider refund
  confirmed from the order page moves the return on too; a return's transfer
  is confirmed only from the return.
- One credit note per return: its lines (units, net unit price, amount,
  deduction, net, tax rate), the fees on their own line, the tax per line
  rate. The credit note PDF lists the returned articles. The customer gets
  one « Retour remboursé » e-mail with the amounts, instead of one e-mail per
  refund.
- The return's refund amounts on the admin detail (refunds, credit note, who
  asked and finished the refund), on the customer's return (`refund_state`,
  amounts, `credit_note_id`), and the `received` / `refund_pending` queues in
  `/admin/returns/count`.
- Back office, « Retours » page: a « Rembourser » action on a received
  return for the accountant and the administrator. The dialog shows the
  proposal (lines with their amount and VAT rate, a deduction per line with
  its required reason, the fees, the return postage for a defect or a wrong
  article), the total and its spread over the payments, recomputed as the
  accountant types (the proposal now also gives every payment the refund can
  draw on, `sources`, and `balance_given_up`); a notice says that a transfer
  is made outside the site and confirmed afterwards. A refund under way
  offers « Confirmer le virement » (the IBAN is shown in clear only after
  « Afficher l'IBAN »), « Confirmer le remboursement » and « Relancer le
  remboursement ». The detail shows the refund amounts, the refund
  operations, the refund steps in the timeline and a link to the credit note
  PDF. The « Retours » menu counter counts the returns to refund for the
  accountant. Errors and blockers are translated from their codes.
- Storefront: the customer's returns show the refund under way or done with
  its amount (and the deduction with its reason), and a link to the return's
  credit note.
- Operator alerts `returns.refund_failed` and `returns.credit_note_failed`;
  16 new API error codes (`return.refund.*`, `return.iban_unavailable`,
  `order.balance_cancelled`).

### Changed

- A refund recorded for a return keeps its link (`refunds.return_id`), its
  kind (`provider`, `manual`, `store_credit`) and the idempotency key sent to
  the provider (PayPal's `PayPal-Request-Id` is now the refund's id for the
  returns' refunds). The `payment.refunded` event carries `return_id`; for a
  return's refund the per-refund credit note, the per-refund customer e-mail
  and the gift-card « partial refund » alert are skipped.
- A deposit order whose balance is unpaid can be refunded only when the whole
  order comes back: the deposit goes back, the balance is given up
  (`orders.balance_cancelled_at`), its waiting payments are cancelled and it
  is never asked again (`order.balance_cancelled` on a manual request). A
  partial return of such an order is refused (`return.refund.balance_unpaid`).
  When the order comes back over several returns, each one gives back its
  share of the deposit (`balance_share_ratio` on the proposal: what was
  collected over the order total) and the last one what is left, so that
  each return's deduction is taken on its own goods. The balance is not
  given up while instalments were already received on it
  (`return.refund.balance_receipts`).
- An order with an authorised, not captured payment is refused
  (`return.refund.payment_not_captured`): capture it first.
- New invoices carry `order_line_id` and `product_id` on each line (older
  invoices are matched by description, quantity and price). The return
  postage reimbursed is refunded with the money but stays off the credit
  note: the refunds of a return may exceed its credit note by that amount. It
  is drawn on the order's payments while they hold enough; the part they
  can no longer give back (an order coming back whole) is credited to the
  customer's wallet (`return_requests.postage_wallet_amount`, no payment
  refund).
- A provider call that breaks without a clear refusal (a PayZen gateway
  that does not answer, an unreadable answer, a PayPal timeout after the
  request was sent) no longer rolls back the refunds already made in the
  same operation: the refund stays « pending », to check at the provider,
  then confirmed or marked failed — never retried blindly, which could
  refund twice. A PayZen « ERROR » answer is a plain failure.
- The credit note of a return names the articles as the invoice did (a
  product renamed since keeps its invoiced name and reference).
- Reading a customer's IBAN writes its audit line first, in the same
  transaction: no audit line, no IBAN. « Afficher l'IBAN » is offered only
  when the return holds one (not for a purchase order).
- The refund of a return to the wallet is labelled in the customer's
  language in the wallet history.
- Downgrading the lot 4 migration is refused while a return has a refund
  under way (`refund_pending`): settle it first.
- A refused return, or one closed without a refund, forgets the customer's
  IBAN at once (`iban_erased_at`): no transfer will be made with it.
- Back office, return detail: the unit price shown is the net one the
  customer paid (the line's discount spread over its units), with the price
  before discount below it; the credit note's link appears by itself once the
  note is issued, without reopening the return; only the accountant and the
  administrator get the PDF link (the others see the note's number); the
  browser's Back button closes an open return; the wallet is labelled
  « Porte-monnaie » (no longer « Avoir », the credit note's word); the card
  refund confirmation says to make the refund in the provider's back office
  when it was not sent automatically.
- Storefront: the refunded return postage is shown apart (it is not on the
  credit note), and the order page opened directly — the « Retour
  remboursé » e-mail's link — shows its returns once the shop configuration
  is read.
