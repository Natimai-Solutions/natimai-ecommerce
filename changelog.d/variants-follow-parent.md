### Fixed

- Variants follow their article: a variant copied the article's pricing mode,
  cost currency, tax rate, category and descriptive fields once, when it was
  created, so an article switched to « Prix TTC fixé » afterwards left its
  variants on « Local » — their typed price ignored, « Sur devis » without a
  cost — and on the previous category's characteristics. Changing one of these
  fields on the article now carries it to the variants that still had the
  article's previous value (a variant given its own value keeps it) and
  reprices them.

### Added

- Back office, variants of an article: a notice lists the variants that no
  longer match the article and « Aligner sur l'article » puts them back on its
  pricing mode, cost currency, tax rate and category
  (`POST /admin/products/{id}/variants/realign`). The variant form reads the
  variant's own pricing mode to tell whether its price is typed or computed.
- Back office, variant form: « Supplément sur le prix du parent » is no longer
  offered on a variant whose price is computed from its cost (« Local » or
  « Import »), where it had no effect.
- A variant brought from a computed price to a fixed one without a price of
  its own (following its article, « Aligner sur l'article », or its pricing
  mode changed in its form) keeps its last computed price as its fixed price
  instead of falling to 0 (« Sur devis »).
