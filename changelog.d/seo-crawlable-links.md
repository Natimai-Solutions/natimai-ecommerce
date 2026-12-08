### Added

- Storefront footer: the shop's main categories (first level, with products
  on sale, up to 8) as links to their catalogue pages, on every page and in
  the server render (`GET /category/sitemap` tells which have products; the
  server render keeps that list five minutes rather than asking on every page
  view).

### Changed

- Catalogue: the category chips are links to each category's page
  (`/catalogue?cat=<id>`, `?lang=en` kept on an English page) that search
  engines can follow; a plain click still filters in place, a ctrl- or
  middle-click opens the page in a new tab.
- Catalogue pagination: each page is a link rendered by the server (filters
  and language kept, no `page` parameter for the first page).
- Product breadcrumb: the catalogue and category links carry the page's
  language (`?lang=en`), in the category page's canonical form.
- Internal search results (`/catalogue?q=…`) are `noindex, follow`, without
  canonical or `hreflang` links.
