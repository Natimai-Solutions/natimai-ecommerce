### Fixed

- The listing could show another price than the product page after an
  upgrade. The page prices live; the listing, the search and the price sorts
  read the stored price (`sale_price_cached`), which was only recomputed on
  a write or at night. A version that changed a pricing default with no
  write (rounding by 100) left 163 754 F in the listing and 163 800 F on the
  page until the nightly refresh. The worker now compares, when it starts,
  the pricing parameters in force with those the stored prices were computed
  with, and re-prices the catalogue when they differ (once after this
  upgrade). A change of the formula itself is declared by
  `PRICING_FORMULA_VERSION` (`app/tasks/pricing_tasks.py`).
