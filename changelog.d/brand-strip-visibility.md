### Added

- Admin brands: each brand tells whether the homepage brand strip shows it,
  or the first reason it does not (to validate, hidden, no page address, no
  product on the storefront, no published strip, not chosen, beyond the
  strip's number of brands), next to how many of its products the storefront
  shows. The server computes it with the strip's own rule (`strip_status`,
  `storefront_product_count` on the admin brand listing).
- Admin homepage: the brand strip explains its two modes, and a brand chosen
  by hand that the strip will leave out is flagged with the reason.

### Fixed

- Homepage brand strip, brands chosen by hand: a brand with no product the
  storefront shows is left out, as in automatic mode, the brand index and the
  sitemap (its page was empty).
