import { describe, expect, it } from 'vitest';

import { baseProductUnpriced } from './variants';

describe('baseProductUnpriced', () => {
  it('flags a base product sold as is at a fixed price of 0', () => {
    expect(
      baseProductUnpriced({ variants_optional: true, pricing_mode: 'fixed', base_price: '0.00' }),
    ).toBe(true);
    expect(
      baseProductUnpriced({ variants_optional: true, pricing_mode: 'fixed', base_price: '' }),
    ).toBe(true);
  });

  it('leaves a priced base product, a computed price or a shop entry alone', () => {
    expect(
      baseProductUnpriced({ variants_optional: true, pricing_mode: 'fixed', base_price: '120.00' }),
    ).toBe(false);
    expect(
      baseProductUnpriced({ variants_optional: true, pricing_mode: 'import', base_price: '0.00' }),
    ).toBe(false);
    expect(
      baseProductUnpriced({
        variants_optional: true,
        pricing_mode: 'fixed',
        base_price: '0.00',
        sale_mode: 'quote',
      }),
    ).toBe(false);
    expect(
      baseProductUnpriced({ variants_optional: false, pricing_mode: 'fixed', base_price: '0.00' }),
    ).toBe(false);
  });
});
