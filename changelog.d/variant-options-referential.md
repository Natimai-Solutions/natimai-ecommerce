### Added

- Variant options referential: back office → Catalogue → Variant options
  lists the options (Colour, Size…) and their allowed values, in display
  order, with their translations and, for a colour option, a swatch per
  value.
  - The migration fills it from the existing variants and unifies their
    spellings (« couleur = noir » and « Couleur = Noir » become one).
  - Renaming an option or a value updates the variants that carry it, and
    their name when it was made of their options. Merging folds one
    spelling into another (« Couleurs » into « Couleur »), and the variants
    follow. Invoices, quotes and credit notes keep the text they recorded.
  - An option or a value still used by a variant cannot be deleted: it is
    merged instead.
  - Refused: a merge that would leave two variants of one product with the
    same options, or a variant with two different values for one option.

### Changed

- The variant form picks the option and the value from lists drawn from the
  referential; one it lacks is added to it with Enter. A variant takes the
  referential's spelling and order, and options outside it are refused
  (also on API product creation and update).
- The product page's variant selector shows the option and value labels in
  the visitor's language, in the referential's order, with colour swatches.
