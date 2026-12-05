### Added

- Restock rules for the warehouse stock: each product may carry a restock
  threshold and target for its local stock (the shop-wide default threshold
  is the new setting `restock_default_threshold`, 0 = no rule; a product's
  own 0 switches it off; the target defaults to twice the threshold, and so
  does a target not above the threshold that applies). The
  admin Inventory page gains a « To restock » view (local stock, threshold,
  target, quantity to order, sales over 90 days of paid orders), the menu
  shows how many products are due, and the product form edits the threshold
  and target. A daily e-mail, in the operator's language, tells the
  preparers and superusers which products newly fell to their threshold —
  each product once per crossing, again only after its stock went back
  above it (re-armed at once by a stock adjustment or an order's released
  reservation, else by the next daily run).
