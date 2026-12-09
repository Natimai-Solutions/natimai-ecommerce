### Fixed

- Variants follow their article: a variant copied the article's pricing mode,
  cost currency, tax rate, category and descriptive fields once, when it was
  created, so an article switched to « Prix TTC fixé » afterwards left its
  variants on « Local » — their typed price ignored, « Sur devis » without a
  cost — and on the previous category's characteristics. Changing one of these
  fields on the article now carries it to the variants that still had the
  article's previous value (a variant given its own value keeps it, retired
  variants follow too — as they do a switch to a service or a new article
  price) and reprices them.
- A variant brought from a computed price to a fixed one (following its
  article, or its pricing mode changed in its form) keeps the price it was
  sold at — its last computed price — instead of the article's price copied
  when it was created, or 0 (« Sur devis »). With a supplement under a fixed
  article with a price, it is article + supplement again. A price typed on a
  variant under a computed mode before that field was locked (11/2026)
  cannot be told from the article's copy: it gives way too.
- Back office, product form: the « no cost, shown on quote » warning no
  longer shows on an article sold through its variants (its price is its
  cheapest variant's).

### Added

- Back office, variants of an article: a notice lists the variants left on
  another cost currency, tax rate or category than the article (fields the
  variant form does not show) and « Aligner sur l'article » puts them back
  (`POST /admin/products/{id}/variants/realign`). A variant's own pricing
  mode is shown in the list (« Mode propre : … ») and kept by the alignment.
- Back office, variant form: « Supplément sur le prix du parent » is offered
  only on a fixed-price variant of a fixed-price article; a supplement left
  over is cleared when a price is typed instead.
