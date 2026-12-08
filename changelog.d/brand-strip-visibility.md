### Added

- Admin brands: each brand tells whether the homepage brand strip shows it
  (to every visitor, or only on a strip restricted to some visitors:
  language, signed-in customers, price groups), or the first reason it does
  not (no page address, no product on the storefront, not chosen, beyond the
  strip's number of brands; to validate and hidden keep their own badge),
  next to how many of its products the storefront shows. When no brand strip
  is published, one notice says so for the whole page. The server computes
  it with the strip's own rule (`strip_status`, `strip_eligibility`,
  `storefront_product_count` on the admin brand listing).
- Admin homepage: the brand strip explains the selected mode, and a brand
  chosen by hand that the strip will leave out is flagged with the reason
  given by the server, or as beyond the strip's number of brands.

### Fixed

- Homepage brand strip, brands chosen by hand: a brand with no product the
  storefront shows is left out, as in automatic mode, the brand index and the
  sitemap (its page was empty).
