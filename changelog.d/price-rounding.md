### Added

- Prices: computed prices (import and domestic modes) can be rounded to a
  round figure — settings `pricing_rounding_step` (0, 10, 50, 100, 500 or
  1000 in the reference currency; 0 = off) and
  `pricing_rounding_mode` (`up`, never below the computed price, default; or
  `nearest`). On by default: up to a multiple of 100, so after the upgrade the
  nightly re-pricing (or any change to these settings) rounds the computed
  prices of the catalogue. The rounding applies to the tax-inclusive price after the
  payment commission (163 754 → 163 800 F with step 100); the price excl. tax
  is derived from it as before. The step used is capped at 1 % of the price,
  so cheap items are rounded with a smaller step or not at all. Fixed prices
  typed by the admin are never rounded; group discounts and promotions apply
  on the rounded price. A change re-prices the catalogue. The product form's
  margin panel shows the computed price before rounding when it differs.
