### Added

- Admin order detail: a payment awaiting validation (cheque, transfer, cash,
  purchase order) can now be rejected from the order, not only approved or
  collected. The order and « Validation des paiements » share the same
  buttons and dialogs (`PaymentDecisionActions`: documents, approve /
  collect, reject); the reject dialog says what follows (customer e-mail,
  order to « Paiement refusé », stock released); with instalments already
  received on a manual payment, Reject is disabled and says to cancel them
  first. The order's payments gain `is_document` and `awaiting_validation`
  (same rule as the validation list).
