### Added

- Returns and withdrawal, foundations (module « Retours et rétractation »,
  off by default):
  - the order keeps its delivery date (`delivered_at`, set when it moves to
    « Delivered », cleared if it goes back on its way), the start of the
    withdrawal period; orders already delivered take their last change date;
  - the order keeps whether a consumer or a professional bought it
    (`customer_kind`, frozen at checkout: professional with a business
    registration number on the invoice or in a validated price group);
  - a « Returnable » switch on the product form (on by default): off, the
    product page says the article is excluded from the right of withdrawal;
  - settings: withdrawal period (14 days by default), return address and
    return instructions;
  - one eligibility rule for every screen: withdrawal for consumers within
    the period on a returnable article, a defect while under warranty, a
    delivery error at any time; services and gift cards are never returned.
