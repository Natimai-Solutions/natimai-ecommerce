### Changed

- Settings, modules and legal identity: the API serves their labels,
  descriptions, categories and units in English, and the back office
  translates them by key from its own files
  (`admin-frontend/src/i18n/settingsCatalog/{fr,en}.json`). A setting whose
  wording depends on the territory carries a `text_key`. A test checks that
  both languages hold the same entries and that the English one matches the
  server word for word.
- Recorded errors are codes the back office translates: a refused webhook
  address or redirect (`webhook.url_refused`, `webhook.redirect_refused`)
  and the reminders of a grouped departure
  (`departure.reminder.no_webhook_url`, `departure.reminder.departure_closed`,
  new column `error_code`, migration `c4d1a7e90b52`).
- Margin preview: its note is a code (`note_code`, `note_details`) the back
  office translates; `note` is the English fallback.
- Lines the operator reads in a journal (task runs, abandoned or dismissed
  outbox events, shipping legs, consolidation, gift card notes, payment
  amount mismatch) and the output of the release readiness script are
  operator messages, in the operator's language.
- Reasons written on a store credit, loyalty or gift card movement are
  worded in the customer's language when they are recorded, instead of
  always in French. Movements already recorded keep their text.
- Order and per-SKU CSV exports: column headers follow the language of the
  request.
- Back office: payment provider names come from its language files
  (`method.provider_labels`) instead of French literals.
- OpenAPI schema: the remaining French descriptions of fields, parameters
  and routes, and the docstrings that reach the schema, are in English.
