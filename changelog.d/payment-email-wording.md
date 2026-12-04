### Fixed

- E-mails: every amount is formatted for the reader's language (`15 000
  XPF`, `15,000 XPF`) through the renderer's `money` helper, which no
  template used (`15000.00 XPF`).
- Staff payment e-mail (`admin_payment_event`): no raw event code (the title
  says it), the payment method by its name (else its type, in the operator's
  language, keys `notify.method.<code>`), the reference only when it differs
  from the payment id, no transfer instructions under « Motif » for a new
  order (a refusal shows « Motif du refus », a validation « Commentaire »),
  and a link to the back-office page to act on.
- E-mail sender name: without `MAILGUN_FROM_NAME` / `EMAILS_FROM_NAME`, the
  shop name (back-office setting) instead of `PROJECT_NAME` (« FastAPI
  Ecommerce »).
