### Added

- Admin → Settings → Prices: a "Recalculate prices" button queues the
  recalculation of the price the catalogue shows for every product
  (`POST /admin/pricing/refresh`), instead of waiting for the nightly run or
  editing a pricing setting to provoke it.
