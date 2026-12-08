import { describe, expect, it } from 'vitest';
import type { components } from '@app/api-types';

import {
  canonicalProductRoute,
  getProductRoute,
  packLineRoute,
  productPath,
  VARIANT_QUERY,
  variantOptionsFromQuery,
} from './productRoute';

type ProductPublic = components['schemas']['ProductPublic'];

const variants = [
  { id: 'v8', variant_options: { Mémoire: '8 Go' } },
  { id: 'v16', variant_options: { Mémoire: '16 Go' } },
];

describe('the ?variante= link of a product page', () => {
  it("selects the named variant's option values", () => {
    const options = variantOptionsFromQuery({ [VARIANT_QUERY]: 'v16' }, variants);
    expect(options).toEqual({ Mémoire: '16 Go' });
    // A copy: choosing another option does not alter the variant list.
    options!['Mémoire'] = '32 Go';
    expect(variants[1]!.variant_options).toEqual({ Mémoire: '16 Go' });
  });

  it('ignores an unknown or foreign variant, or no variant named', () => {
    expect(variantOptionsFromQuery({ [VARIANT_QUERY]: 'other' }, variants)).toBeNull();
    expect(variantOptionsFromQuery({}, variants)).toBeNull();
    expect(variantOptionsFromQuery({ [VARIANT_QUERY]: ['v8'] }, variants)).toBeNull();
    expect(variantOptionsFromQuery({ [VARIANT_QUERY]: 'v8' }, [])).toBeNull();
  });

  it('keeps the variant when it redirects to the canonical slug', () => {
    const query = { [VARIANT_QUERY]: 'v8' };
    expect(canonicalProductRoute('p1', 'PC bureau', 'ancien-nom', query)).toEqual({
      name: 'product-detail',
      params: { id: 'p1', slug: 'pc-bureau' },
      query: { [VARIANT_QUERY]: 'v8' },
    });
    expect(canonicalProductRoute('p1', 'PC bureau', 'pc-bureau', query)).toBeNull();
  });
});

describe('one address per product, whatever the language', () => {
  it("keeps the API's source-language slug on the English page", () => {
    const query = { lang: 'en' };
    // Shown in English (« Desktop PC »), the slug stays the French one.
    expect(canonicalProductRoute('p1', 'Desktop PC', 'pc-bureau', query, 'pc-bureau')).toBeNull();
    expect(canonicalProductRoute('p1', 'Desktop PC', 'desktop-pc', query, 'pc-bureau')).toEqual({
      name: 'product-detail',
      params: { id: 'p1', slug: 'pc-bureau' },
      query: { lang: 'en' },
    });
    const product = { id: 'p1', name: 'Desktop PC', slug: 'pc-bureau' } as ProductPublic;
    expect(getProductRoute(product)).toEqual({
      name: 'product-detail',
      params: { id: 'p1', slug: 'pc-bureau' },
    });
    expect(productPath(product)).toBe('/produit/p1/pc-bureau');
    expect(productPath({ id: 'p2', name: 'Écran 4K' })).toBe('/produit/p2/ecran-4k');
  });
});

describe('a configuration line link', () => {
  const product = { id: 'v8', name: 'PC bureau — 8 Go' } as ProductPublic;

  it("points a variant to its parent's page, preselecting it", () => {
    expect(packLineRoute({ product, parent_id: 'p1', parent_name: 'PC bureau' })).toEqual({
      name: 'product-detail',
      params: { id: 'p1', slug: 'pc-bureau' },
      query: { [VARIANT_QUERY]: 'v8' },
    });
  });

  it('points any other product to its own page', () => {
    expect(packLineRoute({ product, parent_id: null })).toEqual({
      name: 'product-detail',
      params: { id: 'v8', slug: 'pc-bureau-8-go' },
    });
  });
});
