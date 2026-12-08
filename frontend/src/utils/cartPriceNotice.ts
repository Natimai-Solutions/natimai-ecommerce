import type { CartPriceChange } from '@/stores/cart';

/** One line of the price notice, its amounts already formatted. */
export type PriceNoticeLine = {
  productId: string;
  name: string;
  from: string;
  to: string;
  /** The price went down (the customer pays less). */
  down: boolean;
};

/**
 * The notice's lines, in the order the moves were found. `nameOf` gives the
 * product's name as this page knows it (the customer's language), falling
 * back on the server's; `format` is the shop's money formatter.
 */
export function priceNoticeLines(
  changes: CartPriceChange[],
  nameOf: (productId: string) => string | null | undefined,
  format: (amount: number) => string,
  fallbackName: (productId: string) => string,
): PriceNoticeLine[] {
  return changes.map((change) => ({
    productId: change.product_id,
    name: nameOf(change.product_id) || change.product_name || fallbackName(change.product_id),
    from: format(change.previous_unit_price),
    to: format(change.current_unit_price),
    down: change.current_unit_price < change.previous_unit_price,
  }));
}
