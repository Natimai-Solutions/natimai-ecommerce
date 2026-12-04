### Changed

- Products: an article with no supplier is priced locally (`domestic`: cost,
  margin and tax, no import freight nor customs) by default. At creation the
  server applies it when the payload sets no pricing mode, no supplier and no
  origin place (an origin place set by hand keeps deciding the customs
  regime, a service stays at its fixed price); removing the supplier of a
  manual article priced `import` switches it to `domestic`, unless the same
  edit sets the mode or the article keeps an origin place set by hand. The
  product form defaults a new article to « Local » (« Prix TTC fixé » in a
  simple shop) and switches an imported article to « Local » when its
  supplier is cleared. A data migration converts the existing articles with
  no supplier, no origin place and the historical `import` default (services
  and supplier-managed articles excepted); its downgrade restores exactly
  those rows.

### Fixed

- Supplier purchase orders: the units the checkout served from the shop's own
  stock are no longer ordered again from the supplier. A line served
  entirely from local stock is left out of the purchase order, a split line
  orders only its supplier part; a line with no recorded split (older
  orders) still orders its full quantity.
- Grouped departures: the shortage check at close, the minimum number of
  units and the expected quantities of the goods receipt (and the units of
  the margin dashboard) count only the units bought from the supplier, and
  an order served entirely from local stock is no longer attached to the
  next departure.
