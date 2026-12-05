import { describe, expect, it } from 'vitest';

import { coveredByLocalStock, optionEtaDays } from './deliveryEstimate';

describe('optionEtaDays', () => {
  it('shows the order estimate', () => {
    expect(optionEtaDays({ eta_days: 2, order_eta_days: 10 })).toBe(10);
    expect(optionEtaDays({ eta_days: 2, order_eta_days: 2 })).toBe(2);
  });

  it('shows nothing when the order estimate is unknown', () => {
    expect(optionEtaDays({ eta_days: 2, order_eta_days: null })).toBeNull();
  });

  it('falls back to the mode delay on an older payload', () => {
    expect(optionEtaDays({ eta_days: 2 })).toBe(2);
    expect(optionEtaDays({ eta_days: null })).toBeNull();
  });
});

describe('coveredByLocalStock', () => {
  const products = {
    a: { local_quantity: '4.00' },
    b: { local_quantity: '0' },
    c: {},
  };

  it('is true when local stock covers every line', () => {
    expect(coveredByLocalStock([{ product_id: 'a', quantity: 4 }], products)).toBe(true);
  });

  it('adds up the lines of one product', () => {
    expect(
      coveredByLocalStock(
        [
          { product_id: 'a', quantity: 3 },
          { product_id: 'a', quantity: 2 },
        ],
        products,
      ),
    ).toBe(false);
  });

  it('is false for a partial split or a supplier article', () => {
    expect(coveredByLocalStock([{ product_id: 'a', quantity: 5 }], products)).toBe(false);
    expect(
      coveredByLocalStock(
        [
          { product_id: 'a', quantity: 1 },
          { product_id: 'b', quantity: 1 },
        ],
        products,
      ),
    ).toBe(false);
    expect(coveredByLocalStock([{ product_id: 'c', quantity: 1 }], products)).toBe(false);
  });

  it('is false when unknown or empty', () => {
    expect(coveredByLocalStock([{ product_id: 'z', quantity: 1 }], products)).toBe(false);
    expect(coveredByLocalStock([], products)).toBe(false);
  });
});
