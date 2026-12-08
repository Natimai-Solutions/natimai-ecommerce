### Added

- Back office, product variants: a retired variant can be put back on sale
  (`POST /admin/products/{id}/variants/{variant_id}/reactivate`); refused
  when another active variant carries the same options.

### Changed

- Back office, product variants: under a product whose price is computed
  (local or import mode) the variant's sale price is shown read-only as
  computed and the cost is marked required, instead of a free price field
  whose value was ignored.
- Back office, product form: a warning says that an article in a computed
  pricing mode without a purchase cost has no price and shows « on quote ».

### Fixed

- Back office, margin preview: a fixed price without a purchase cost showed
  neither the tax nor the price excluding tax; both depend on the price alone
  and are now shown (the margin stays unknown).
