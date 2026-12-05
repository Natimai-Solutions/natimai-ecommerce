import { describe, expect, it } from 'vitest';

import { modeAfterSupplierRemoved, noSupplierDefaultMode } from './pricingModeDefault';

const REF = 'XPF';

describe('noSupplierDefaultMode', () => {
  it('prices the shop own goods locally', () => {
    expect(
      noSupplierDefaultMode({ placeId: null, costCurrency: 'XPF', referenceCurrency: REF }),
    ).toBe('domestic');
    expect(
      noSupplierDefaultMode({ placeId: null, costCurrency: null, referenceCurrency: REF }),
    ).toBe('domestic');
  });

  it('lets an origin place set by hand decide', () => {
    expect(
      noSupplierDefaultMode({ placeId: 'p1', costCurrency: 'XPF', referenceCurrency: REF }),
    ).toBe('import');
  });

  it('keeps the import formula for a cost in a foreign currency', () => {
    expect(
      noSupplierDefaultMode({ placeId: null, costCurrency: 'eur', referenceCurrency: REF }),
    ).toBe('import');
  });
});

describe('modeAfterSupplierRemoved', () => {
  const base = {
    placeId: 'warehouse',
    previousSupplierPlaceId: 'warehouse',
    costCurrency: 'XPF',
    referenceCurrency: REF,
  };

  it('switches an import article inheriting the supplier warehouse to domestic', () => {
    expect(modeAfterSupplierRemoved({ ...base, mode: 'import' })).toBe('domestic');
  });

  it('keeps fixed and domestic', () => {
    expect(modeAfterSupplierRemoved({ ...base, mode: 'fixed' })).toBe('fixed');
    expect(modeAfterSupplierRemoved({ ...base, mode: 'domestic' })).toBe('domestic');
  });

  it('keeps import for a hand-set place or a foreign cost', () => {
    expect(modeAfterSupplierRemoved({ ...base, mode: 'import', placeId: 'other' })).toBe('import');
    expect(modeAfterSupplierRemoved({ ...base, mode: 'import', costCurrency: 'USD' })).toBe(
      'import',
    );
  });
});
