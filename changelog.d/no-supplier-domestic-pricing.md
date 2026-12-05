### Changed

- Products: an article with no supplier is priced locally (`domestic`: cost,
  margin and tax, no import freight nor customs) by default. At creation the
  server applies it when the payload sets no pricing mode, no supplier and no
  origin place (an origin place set by hand keeps deciding the customs
  regime, a service stays at its fixed price); removing the supplier of a
  manual article priced `import` switches it to `domestic`, unless the same
  edit sets the mode or the article keeps an origin place set by hand. A cost
  in a foreign currency (a price paid abroad, which has not yet borne the
  freight and the customs) always keeps the import formula. The product form
  follows the same rule: a new article starts at « Local » (« Prix TTC
  fixé » in a simple shop) and, until the admin picks a mode, goes back to
  « Import » when an origin place or a foreign cost currency is chosen; an
  imported article switches to « Local » when its supplier is cleared. An
  article detached from a supplier (« Détacher ») keeps its mode: its cost is
  still the supplier's price and its origin place stays. A data migration
  converts the existing articles with no supplier, no origin place, a cost in
  the reference currency and the historical `import` default (services and
  supplier-managed articles excepted); its downgrade restores exactly those
  rows.

### Fixed

- Supplier purchase orders: the units the checkout served from the shop's own
  stock are no longer ordered again from the supplier. A line served
  entirely from local stock is left out of the purchase order, a split line
  orders only its supplier part; a line with no recorded split (older
  orders) still orders its full quantity.
- Grouped departures: the purchase order per SKU (« Bon de commande par
  SKU », screen and CSV), the shortage check at close, the minimum number of
  units and the expected quantities of the goods receipt (and the units of
  the margin dashboard) count only the units bought from the supplier, and
  an order served entirely from local stock is no longer attached to the
  next departure.
