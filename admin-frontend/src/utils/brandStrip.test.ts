import { describe, expect, it } from 'vitest';

import { chosenBrandProblem, stripStatusTone } from './brandStrip';

const ready = { is_validated: true, is_active: true, slug: 'acer', storefront_product_count: 3 };

describe('stripStatusTone', () => {
  it('tells shown, a sheet to fix and a strip setting apart', () => {
    expect(stripStatusTone('shown')).toBe('ok');
    expect(stripStatusTone('no_storefront_product')).toBe('warn');
    expect(stripStatusTone('not_validated')).toBe('warn');
    expect(stripStatusTone('beyond_limit')).toBe('neutral');
    expect(stripStatusTone('no_live_strip')).toBe('neutral');
  });
});

describe('chosenBrandProblem', () => {
  it('lets a ready brand show', () => {
    expect(chosenBrandProblem(ready)).toBeNull();
  });

  it('flags a brand with no product on the storefront', () => {
    expect(chosenBrandProblem({ ...ready, storefront_product_count: 0 })).toBe(
      'no_storefront_product',
    );
  });

  it('gives the first reason, in the server order', () => {
    expect(chosenBrandProblem({ ...ready, is_validated: false, storefront_product_count: 0 })).toBe(
      'not_validated',
    );
    expect(chosenBrandProblem({ ...ready, is_active: false })).toBe('hidden');
    expect(chosenBrandProblem({ ...ready, slug: '' })).toBe('no_slug');
  });
});
