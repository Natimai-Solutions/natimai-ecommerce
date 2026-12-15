### Changed

- Supplier catalogue import: a product the import could not write
  (`sync_errors` of the import response, of `GET /suppliers/{code}/import-file/{id}`
  and of the import's log) is `{sku, code, message, details}` instead of
  `{sku, error}`. An ambiguous match has the new code
  `supplier.sync.ambiguous_match` (details `match_key`, `candidates`), a coded
  error keeps its own, any other failure has no code and its text as
  `message`. Entries recorded before are read as `message` without a code.
- Import dry run: each detailed row (`sample_resolutions`) says why it
  resolves as it does with a stable `reason` (`empty_identity`, `filtered`,
  `category_skipped`, `ambiguous`, `below_threshold`,
  `below_threshold_hidden`, `hidden_by_mapping`, `disabled_by_filter`,
  `draft_by_mapping`) and its values in `reason_details` (`candidates`,
  `min_quantity` / `min_price`); `message` is its English text, French before.
- Supplier health (`GET /suppliers/{code}/health`): a failed probe says why
  with a `code` of the shared catalogue and its `details`
  (`supplier.credentials.not_configured`, `supplier.sync.disabled`,
  `supplier.feed.misconfigured`, the feed error's own code, and the new
  `supplier.health.api_failed` for the Ingram Micro probe with `error`).
- Integration settings: the JSON schema titles and descriptions of
  `Supplier.settings` and the online-file integration's name are English (the
  back office has its own labels and hints); the supplier code's validation
  message and the "no delivery address" purchase-order error are English.
- Shipping: advancing a consolidation answers its counts (`advanced`,
  `total`, `regrouped_into`, `not_grouped`) and delivering one the number
  delivered (`delivered`), next to the English `message`.

### Fixed

- Back office: no server text is shown any more in the supplier screens
  (sync errors, dry-run notes, connection test, sync started, integration
  names, setting labels and hints, the invalid-JSON message of a setting,
  which named no field before), in the shipping screens (next leg, lot
  advanced or delivered) and for a refund or a capture of an order: each is
  worded from the back office's own texts, in French or in English. A capture
  pending at PayPal now reads "payment captured", like the others.
- Storefront: the password reset and guest-activation calls no longer return
  the server's text (the pages already used their own).
