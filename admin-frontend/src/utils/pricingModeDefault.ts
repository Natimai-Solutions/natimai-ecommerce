/**
 * Pricing mode of an article with no supplier — the same rule as the server
 * (`app/features/product/services/product_update.py`).
 *
 * No supplier means the shop's own goods, priced locally (`domestic`: cost,
 * margin and tax). The import formula stays when:
 * - an origin place is set by hand: the place decides the customs regime
 *   (a place on the shop's territory prices it locally all the same);
 * - the cost is in a foreign currency: a price paid abroad has not yet borne
 *   the freight and the customs.
 */

export type PricingModeValue = 'import' | 'domestic' | 'fixed';

/** Whether a cost currency is not the shop's reference currency. */
export function costBoughtAbroad(costCurrency: string | null, referenceCurrency: string): boolean {
  return !!costCurrency && costCurrency.toUpperCase() !== referenceCurrency.toUpperCase();
}

/** Default mode of a new article with no supplier, as the server would pick it. */
export function noSupplierDefaultMode(opts: {
  placeId: string | null;
  costCurrency: string | null;
  referenceCurrency: string;
}): 'import' | 'domestic' {
  if (opts.placeId) return 'import';
  return costBoughtAbroad(opts.costCurrency, opts.referenceCurrency) ? 'import' : 'domestic';
}

/**
 * Mode once the supplier is removed: an imported article becomes local,
 * unless an origin place set by hand (not the old supplier's warehouse) or a
 * cost in a foreign currency says it is bought abroad. `fixed` / `domestic`
 * are kept.
 */
export function modeAfterSupplierRemoved(opts: {
  mode: PricingModeValue;
  placeId: string | null;
  previousSupplierPlaceId: string | null;
  costCurrency: string | null;
  referenceCurrency: string;
}): PricingModeValue {
  if (opts.mode !== 'import') return opts.mode;
  const handSetPlace = !!opts.placeId && opts.placeId !== opts.previousSupplierPlaceId;
  if (handSetPlace || costBoughtAbroad(opts.costCurrency, opts.referenceCurrency)) {
    return 'import';
  }
  return 'domestic';
}
