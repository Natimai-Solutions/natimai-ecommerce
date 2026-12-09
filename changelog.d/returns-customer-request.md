### Added

- Returns and withdrawal, the customer's request (module « Retours et
  rétractation », still off by default):
  - from « Mes commandes », a customer asks to return units of a delivered
    order for a withdrawal, a defect or a delivery error; the form gets, per
    order line, the units bought, those already in a return that was not
    refused, what is left and the refusal for each reason, plus the
    withdrawal deadline (`GET /orders/me/{id}/returns/eligibility`,
    `POST /orders/me/{id}/returns`);
  - each request gets a number `RET-YYYY-NNNNN` and is followed from the
    account (`GET /returns/me`, `GET /returns/me/{id}`); two requests can
    never ask for more units than were bought (the order row is locked);
  - an order paid by transfer, cheque or cash asks for the IBAN and the
    account holder: checked (mod-97 key), stored encrypted, only ever shown
    masked;
  - a withdrawal keeps the declaration as the customer made it (text,
    version, date);
  - a defect or a delivery error takes up to five photos or PDFs, checked
    like the messaging files (antivirus, metadata removed, HEIC converted);
  - e-mails « return request received » to the customer (French and
    English) and to the customer service team;
  - the order line id in the lines of « Mes commandes » and `can_return` on
    the order detail;
  - the account export includes the returns; deleting the account keeps them
    for the books without the bank details, the comment, the photos and the
    name signing a withdrawal declaration (the declaration, its date and
    version stay);
  - storefront: « Retourner un article » on the order page opens the form
    (reason with the reason it is closed when it is, the withdrawal deadline,
    quantities bounded per line with the line's refusal explained, comment,
    photos for a defect or a delivery error, IBAN and holder when needed,
    the withdrawal declaration to confirm, who pays the return shipping),
    then shows the `RET-…` number; a refused photo can be sent again from
    that confirmation, and a refusal on stale quantities reloads them; the order page
    lists its returns and the
    account has a « Retours » tab with each request's status.

