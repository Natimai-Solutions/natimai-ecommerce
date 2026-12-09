### Added

- Returns and withdrawal, the back office (module « Retours et
  rétractation », still off by default):
  - the returns queue `GET /admin/returns` (one page and the count; filters
    on status and reason, search on the return number, the order number and
    the customer's e-mail or name, sorted by request date by default),
    `GET /admin/returns/count` (returns to decide, parcels to receive) and
    one return `GET /admin/returns/{id}` (lines with the units bought and
    asked for, price, serial numbers, condition and units received;
    customer, order, comment, photos to download, masked bank details,
    withdrawal declaration, timeline and who did what, the team's note, the
    actions open to the signed-in user);
  - the customer service accepts (`POST …/accept`, an optional message) or
    refuses (`POST …/reject`, a reason) a requested return, and closes an
    accepted or received one without a refund (`POST …/close`: an exchange,
    a repair, a goodwill gesture); the preparer receives the parcel of an
    accepted return (`POST …/receive`): per line the units received (a
    partial reception is allowed) and their condition (resellable, damaged,
    defective); the accountant reads the returns (the refund comes later);
    administrators do everything; anyone of them keeps the team's note
    (`PATCH /admin/returns/{id}`, never shown to the customer);
  - on reception, resellable units go back to the sellable stock (restock
    alerts re-armed) and damaged or defective ones to the after-sales place
    « SAV / non vendable », created on first use and never counted as
    sellable; the units go to the product's active stock row; each credit
    is a stock movement with the new reference type `return`;
  - each change locks the return and checks its status again: a wrong
    transition, or a second reception, answers 409 `return.status_invalid`;
    a refused return frees its units for a new request, and so do the units
    of a received return that never came back; a refusal reason of spaces
    alone is refused (422);
  - e-mails to the customer, in the request's language (French and English):
    return accepted (the return number to write on the parcel, the return
    address and instructions of the settings, who pays the shipping: the
    customer for a withdrawal, the shop for a defect or a delivery error),
    refused (the reason), received, closed;
  - « Retours à traiter » counter (`returns_requested`) on the admin
    dashboard;
  - admin « Retours » screen (menu « Ventes », next to the orders, shown
    while the module is on to administrators, the customer service, the
    preparer and the accountant; `/returns/<id>` opens one return, the link
    of the team's e-mail): the list with its filters, search and pages, and
    a menu counter of what waits for the signed-in person (returns to decide
    for the customer service, parcels to receive for the preparer); the
    detail shows the lines, customer, order, comment, photos, masked bank
    details, declaration, timeline and the team's note, with the actions the
    person may take (accept with an optional message, refuse with a reason,
    record the reception line by line with where the units go, close); a
    « Retours » tile on the dashboard and the order's returns on its page;
  - storefront: a return's row shows, once accepted, the number to write on
    the parcel, the return address, the instructions, the team's message and
    who pays the shipping; once refused, the reason; once closed, the note.

### Changed

- The team's e-mail about a new return request links to the return in the
  back office instead of the order.
- The stock list of the back office (`GET /admin/inventory`) only reads the
  sellable stock row of a product: units on another place (the after-sales
  place) no longer list the product twice.
- Deleting an account also clears the team's note on its returns; the
  account export leaves it out.
