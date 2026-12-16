### Fixed

- Supplier catalogue import (uploaded file and online feed): the API no longer
  answers in French. Every refusal has its own error code, English text and
  details, in the shared catalogue (English and French), and the back office
  says why in its own language (empty file, `.xls` format, no header row,
  antivirus, workbook too large, HTTP error of the supplier's server, login
  refused, private address, feed misconfigured…) instead of the generic
  "The file could not be read" / "The supplier's file could not be fetched".
  `supplier.import.unreadable` and `supplier.feed.unreachable` now only cover
  an unreadable workbook and a network failure; the HTTP statuses are
  unchanged and the import errors' details also carry the file name.
- Rejected rows of an import (`row_errors`, in the response and in the
  import's log) carry a code and details next to their English text; the back
  office translates them. Rows recorded before keep their text only.
- A failed background import keeps its error's code and details
  (`error_code`, `error_details` of `GET /suppliers/{code}/import-file/{id}`)
  next to the English `error_message`: the back office shows it in its own
  language.
- Column-mapping problems (`mapping_problems`, `details.problems`), the feed's
  configuration problems and its health message are in English; the "invalid
  mapping" error of `/admin/suppliers` has the catalogue's text instead of the
  list of problems (still in `details.problems`).
- Online feed: an incomplete stored column mapping (required field not
  mapped, unknown field) no longer stops downloading the file to read its
  headers; only the address and the login are checked first.
