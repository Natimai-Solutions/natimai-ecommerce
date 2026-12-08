### Added

- Sitemap: the catalogue's category pages (`/catalogue?cat=<id>`), for the
  categories the storefront offers that hold at least one product on sale
  (`GET /category/sitemap`, with the date of their latest change).
- Storefront in English for search engines: `?lang=en` gives a page's English
  address (the parameter wins over the cookie and `Accept-Language`, for that
  page only, and links followed from that page keep it). Indexable pages
  carry `hreflang` alternates (`fr`, `en`, `x-default`) and the canonical link
  of the language their address names (the plain address stays the French
  page whatever a cookie shows; a language the shop does not offer falls back
  to the plain address); their JSON-LD addresses follow it too. The sitemap
  lists every page in each offered language with its `xhtml:link` alternates
  (only the default language, and rebuilt after 5 minutes, when the API
  fails to give the languages, products or categories).
- `GET /product/sitemap` gives each product's slug; the sitemap uses it.

### Changed

- A category page is its own canonical (`/catalogue?cat=<id>`, without the
  other filters), no longer `/catalogue`, and carries the category's name in
  its title and its description (else a generic one naming it).
- A product keeps the slug of its source-language name in every language
  (`ProductPublic.slug`): the English page no longer moves to a slug of the
  English name.
- Switching language on a `?lang=` address drops the parameter; filtering the
  catalogue keeps it. Rendered pages answer `Vary: Accept-Language, Cookie`.
