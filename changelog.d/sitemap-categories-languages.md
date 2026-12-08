### Added

- Sitemap: the catalogue's category pages (`/catalogue?cat=<id>`), for the
  categories the storefront offers that hold at least one product on sale
  (`GET /category/sitemap`, with the date of their latest change).
- Storefront in English for search engines: `?lang=en` gives a page's English
  address (the parameter wins over the cookie and `Accept-Language`, for that
  page only). Indexable pages carry `hreflang` alternates (`fr`, `en`,
  `x-default`) and the canonical link of the language shown; the sitemap lists
  every page in each offered language with its `xhtml:link` alternates.

### Changed

- A category page is its own canonical (`/catalogue?cat=<id>`, without the
  other filters), no longer `/catalogue`, and carries the category's name in
  its title and its description (else a generic one naming it).
- A product keeps the slug of its source-language name in every language
  (`ProductPublic.slug`): the English page no longer moves to a slug of the
  English name.
- Switching language on a `?lang=` address drops the parameter; filtering the
  catalogue keeps it. Rendered pages answer `Vary: Accept-Language, Cookie`.
