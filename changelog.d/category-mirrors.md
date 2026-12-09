### Added

- Mirror categories: a category can appear under a second parent
  (« Composants › SSD interne ») and lead to its main category's page
  (« Stockage › SSD interne »). Back office → Categories → New category →
  « Mirror of… »: the mirror keeps its own title and place, nothing else.
  - The storefront page of the mirror's parent lists the main category's
    products, as do its search, its characteristic filters and the home
    page « category » collections. The mirror's chip leads to the main
    category's page; an old link to the mirror is redirected there, and the
    sitemap lists the main category only.
  - A mirror never holds a product, a supplier rule, a promotion, a
    characteristic scope, a suggestion, a home page tile, a blog article, a
    tax, customs or margin default, nor a subcategory. Discounts and
    inherited defaults keep following the main category's own branch.
  - The supplier sync never files products in a mirror, though it carries
    its main category's name.
  - Refused: a mirror of a mirror, a mirror its parent already shows, and
    any placement, move or merge making a category list itself through a
    mirror. A mirrored category is deleted only once its mirrors are; merging
    it moves its mirrors to the merge target.
