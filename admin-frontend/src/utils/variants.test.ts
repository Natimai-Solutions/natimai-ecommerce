import { describe, expect, it } from 'vitest';

import { baseProductUnpriced, variantsOptionalNotice } from './variants';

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

describe('variantsOptionalNotice', () => {
  const unpriced = { variants_optional: true, pricing_mode: 'fixed', base_price: '0.00' };
  const priced = { ...unpriced, base_price: '120.00' };

  it('shows nothing while the item is created (no variants yet)', () => {
    expect(variantsOptionalNotice(unpriced, false)).toBeNull();
    expect(variantsOptionalNotice(priced, false)).toBeNull();
  });

  it('warns or reminds on an existing item', () => {
    expect(variantsOptionalNotice(unpriced, true)).toBe('unpriced');
    expect(variantsOptionalNotice(priced, true)).toBe('reminder');
    expect(variantsOptionalNotice({ ...priced, variants_optional: false }, true)).toBeNull();
  });
});
