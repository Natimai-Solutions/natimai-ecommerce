/**
 * Delivery estimates as the storefront shows them. The server computes them
 * (`lead_times`): goods already in our warehouse (local stock) take the
 * delivery mode's delay only; goods ordered from the supplier add its lead
 * time and the import transit. These helpers only read what it sends.
 */

export interface EstimatedOption {
  /** The delivery mode's own delay (last leg). */
  eta_days: number | null;
  /** The whole order's estimate with this mode (slowest line). */
  order_eta_days?: number | null;
}

/**
 * Days to show for a delivery option: the order's estimate. An older payload
 * without it falls back to the mode's own delay; null shows nothing (a
 * delay is unknown, or nothing ships).
 */
export function optionEtaDays(option: EstimatedOption): number | null {
  if (option.order_eta_days !== undefined) return option.order_eta_days ?? null;
  return option.eta_days ?? null;
}

export interface StockLine {
  product_id: string;
  quantity: number;
}

export interface LocalStockInfo {
  /** Units in our warehouse (decimal string from the API). */
  local_quantity?: string | number | null;
}

/**
 * Whether local stock covers every line (quantities of one product added
 * up), as the checkout reserves it: then the import mode changes the price
 * of these articles but not their delay. False for no line or a product not
 * described yet (unknown: the mode's delay stays shown).
 */
export function coveredByLocalStock(
  lines: StockLine[],
  products: Record<string, LocalStockInfo | undefined>,
): boolean {
  if (lines.length === 0) return false;
  const wanted = new Map<string, number>();
  for (const line of lines) {
    wanted.set(line.product_id, (wanted.get(line.product_id) ?? 0) + line.quantity);
  }
  for (const [productId, quantity] of wanted) {
    const product = products[productId];
    if (!product) return false;
    const local = Number(product.local_quantity ?? 0);
    if (!Number.isFinite(local) || local < quantity) return false;
  }
  return true;
}
