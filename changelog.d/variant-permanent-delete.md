### Added

- A retired variant with no history can be deleted for good (back office →
  product form → Variants, trash button on a retired variant;
  `DELETE /admin/products/{id}/variants/{variant_id}/permanent`). Its cart,
  wishlist, stock-alert, price, supplier-mapping and analytics rows go with
  it. Only a retired variant can go (`product.variant.delete.active`
  otherwise). One that was ordered, quoted, in a supplier order or a
  receipt, has stock or any stock movement (the audited stock history
  stays), belongs to a configuration, has reviews or is targeted by a
  discount is refused (`product.variant.delete.blocked`, the reasons in
  `details.reasons`) and stays retired.
