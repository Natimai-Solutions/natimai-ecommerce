### Changed

- Back office, categories: a new category is created in the full category
  form (name, description, parent, image, VAT, customs, margin) instead of a
  name-only dialog followed by a second, mostly empty one. Only the name is
  required.
- Back office, categories: the form has a single « Name » field, editable at
  any time, in place of a frozen name and a separate « Shop title ». A rename
  is stored as the storefront title; the original name stays what the supplier
  sync matches on and is shown under the field once they differ.
- Back office, categories: the parent, suggested and merge-target pickers
  say they can be searched (« Type to search… »), the suggested categories
  can now be filtered by typing, the list is denser and always
  shows its scrollbar, and entries are sorted naturally
  (« Cat 2 » before « Cat 10 ») with their full path.

### Added

- Back office, categories: a category nothing uses can be deleted (« … » menu
  → Delete, `DELETE /admin/categories/{id}`), which frees its name. The
  deletion is refused while products, sub-categories, categories merged into
  it, supplier rules, discounts, scoped characteristics, other categories
  suggesting it, blog articles or home page tiles and « category »
  collections still point to it, and for a merged category.
