import { describe, expect, it } from 'vitest';

import { parseRestockQuantity, restockAsInventoryItem, restockTargetValid } from './restock';

describe('restock helpers', () => {
  it('reads a blank field as the default and refuses non-integers', () => {
    expect(parseRestockQuantity('')).toBeNull();
    expect(parseRestockQuantity(null)).toBeNull();
    expect(parseRestockQuantity(' 4 ')).toBe(4);
    expect(parseRestockQuantity(0)).toBe(0);
    expect(parseRestockQuantity('2.5')).toBeUndefined();
    expect(parseRestockQuantity('-1')).toBeUndefined();
  });

  it('wants a target above the threshold', () => {
    expect(restockTargetValid('3', '')).toBe(true);
    expect(restockTargetValid('3', '4')).toBe(true);
    expect(restockTargetValid('3', '3')).toBe(false);
    expect(restockTargetValid('', '2')).toBe(true);
    expect(restockTargetValid('0', '2')).toBe(true);
    expect(restockTargetValid('3', 'x')).toBe(false);
  });

  it('opens the adjustment on the local stock of the product', () => {
    const item = restockAsInventoryItem({
      product_id: 'p1',
      product_name: 'Mouse',
      supplier_name: null,
      local_quantity: '2.00',
      threshold: 3,
      threshold_is_default: false,
      target: 6,
      target_is_default: true,
      on_order: '0',
      to_order: '4',
      sold_90d: 7,
      alerted_at: null,
    });
    expect(item).toMatchObject({ product_id: 'p1', local_quantity: '2.00', place_id: null });
  });
});
