import type { InventoryItem, RestockItem } from '@/api/inventory';

/** A restock row, as the stock adjustment dialog reads it (local stock of
 *  the place-less row). */
export function restockAsInventoryItem(row: RestockItem): InventoryItem {
  return {
    product_id: row.product_id,
    product_name: row.product_name,
    is_supplier_managed: false,
    supplier_name: row.supplier_name,
    supplier_quantity: '0',
    local_quantity: row.local_quantity,
    inventory_id: null,
    place_id: null,
  };
}

/** A restock threshold or target as typed in the product form: blank →
 *  `null` (the default applies), else a whole number ≥ 0; `undefined` when
 *  it is not one. */
export function parseRestockQuantity(raw: unknown): number | null | undefined {
  const text = typeof raw === 'number' ? String(raw) : typeof raw === 'string' ? raw.trim() : '';
  if (text === '') return null;
  if (!/^\d+$/.test(text)) return undefined;
  return Number(text);
}

/** A target set beside a threshold must be above it (equal or below, the
 *  suggestion would never bring the stock over the threshold). With a blank
 *  threshold the shop's default applies, unknown here: the server then
 *  ignores a target not above it (twice the threshold instead). */
export function restockTargetValid(threshold: unknown, target: unknown): boolean {
  const t = parseRestockQuantity(target);
  if (t === undefined) return false;
  if (t === null) return true;
  const s = parseRestockQuantity(threshold);
  return s == null || s === 0 || t > s;
}
