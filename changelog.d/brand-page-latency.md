### Fixed

- Storefront: brand pages (`/marque/<slug>`) and the catalogue search no
  longer take several seconds at random. PostgreSQL's JIT, which compiled the
  search's count, page and facet queries again on every visit (5.5 s against
  26 ms for a brand of 10,000 products), is switched off for the
  application's connections (`docs/DEPLOYMENT.md`).
- Storefront: showing a product's price no longer writes to the product.
  The search, the brand page's selection, the homepage, packs and the other
  storefront lists set the displayed price as an in-memory value: an
  `UPDATE products` was flushed for every product shown and its row lock held
  until the request ended, queuing other visitors, the price refresh, the
  supplier sync and the checkout behind it.
- Catalogue search: a product without a cached price is priced in memory for
  the page and left to the pricing task, instead of being written through a
  second database connection on every view. Until that task runs (on a
  price-affecting write, or nightly), such a product shows its price but is
  left out of the price filter and sort, which read the cached price.
- Back office: editing a product starts from its stored reference price, not
  from the sale price shown by the storefront pricing. A new reference equal
  to the shown price is now stored (it was compared with the shown price and
  silently left out of the update), and the cached price is computed from
  the reference.

### Changed

- Product search: `with_facets` (default true) lets a page that shows no
  filter skip the facets; the brand page sends false (four aggregate queries
  fewer).
- Storefront search, suggestions and brand page run with autoflush off: a
  change left on a loaded row is never written by a read, and is logged.
- Storefront server render: the shop configuration and the announcement are
  read in parallel.
