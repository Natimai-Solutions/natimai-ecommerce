import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';

const { searchProducts, getCategorySpecFacets } = vi.hoisted(() => ({
  searchProducts: vi.fn(),
  getCategorySpecFacets: vi.fn(),
}));
vi.mock('@/api/products', () => ({
  searchProducts,
  getCategories: vi.fn(),
  getCategorySpecFacets,
}));
vi.mock('@/i18n/global', () => ({ gt: (key: string) => key, currentLocale: () => 'fr' }));

import { useProductsStore } from './products';

describe('catalogue search (audit 2026-11, F2 / U2)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    searchProducts.mockReset();
  });

  it('shows the results of the latest query, not of the slowest', async () => {
    let finishOld!: (value: unknown) => void;
    searchProducts
      .mockReturnValueOnce(new Promise((resolve) => (finishOld = resolve)))
      .mockResolvedValueOnce({ data: [{ id: 'new' }], count: 1 });
    const store = useProductsStore();

    const old = store.applyFilters({ q: 'ca' });
    await store.applyFilters({ q: 'casque' });
    finishOld({ data: [{ id: 'old' }], count: 1 });
    await old;

    expect(store.items.map((p) => p.id)).toEqual(['new']);
  });

  it('says the catalogue is unavailable instead of « status code 503 »', async () => {
    searchProducts.mockRejectedValueOnce(
      Object.assign(new Error('Request failed with status code 503'), {
        response: { status: 503, data: {} },
      }),
    );
    const store = useProductsStore();
    await store.search();
    expect(store.error).toBe('stores.catalogue_unavailable');
  });

  it('keeps the brand page the search resolved, and drops it with the filter', async () => {
    searchProducts
      .mockResolvedValueOnce({ data: [], count: 0, brand_page: { name: 'HP', slug: 'hp' } })
      .mockResolvedValueOnce({ data: [], count: 0 });
    const store = useProductsStore();

    await store.applyFilters({ manufacturer: 'HP Inc.' });
    expect(searchProducts).toHaveBeenLastCalledWith(
      expect.objectContaining({ manufacturer: 'HP Inc.' }),
    );
    expect(store.brandPage).toEqual({ name: 'HP', slug: 'hp' });

    await store.applyFilters({ manufacturer: null });
    expect(store.brandPage).toBeNull();
  });

  it('never shows the previous brand under another manufacturer', async () => {
    let answerEpson!: (value: unknown) => void;
    searchProducts
      .mockResolvedValueOnce({ data: [], count: 0, brand_page: { name: 'HP', slug: 'hp' } })
      .mockReturnValueOnce(new Promise((resolve) => (answerEpson = resolve)))
      .mockRejectedValueOnce(
        Object.assign(new Error('Request failed with status code 503'), {
          response: { status: 503, data: {} },
        }),
      );
    const store = useProductsStore();

    await store.applyFilters({ manufacturer: 'HP' });
    expect(store.filteredBrandPage).toEqual({ name: 'HP', slug: 'hp' });

    // Pending answer for Epson: no HP link under the Epson filter.
    const pending = store.applyFilters({ manufacturer: 'Epson' });
    expect(store.filteredBrandPage).toBeNull();
    answerEpson({ data: [], count: 0, brand_page: { name: 'Epson', slug: 'epson' } });
    await pending;
    expect(store.filteredBrandPage).toEqual({ name: 'Epson', slug: 'epson' });

    // A failed search for Dell leaves no stale brand link either.
    await store.applyFilters({ manufacturer: 'Dell' });
    expect(store.error).toBe('stores.catalogue_unavailable');
    expect(store.filteredBrandPage).toBeNull();
    expect(store.brandPage).toBeNull();
  });
});

describe('category change', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    searchProducts.mockReset();
    getCategorySpecFacets.mockReset();
  });

  it('shows the skeleton at once, not the previous products under the new title', () => {
    searchProducts.mockReturnValue(new Promise(() => {}));
    const store = useProductsStore();
    void store.applyFilters({ category_id: 'printers' });
    expect(store.loading).toBe(true);
  });

  it('clears the previous category’s spec filters while the next ones load', async () => {
    let answerPrinters!: (value: unknown) => void;
    getCategorySpecFacets
      .mockResolvedValueOnce({ specs: [{ key: 'cpu' }] })
      .mockReturnValueOnce(new Promise((resolve) => (answerPrinters = resolve)));
    const store = useProductsStore();

    await store.loadSpecFacets('laptops');
    expect(store.specFacets).toEqual([{ key: 'cpu' }]);

    const printers = store.loadSpecFacets('printers');
    expect(store.specFacets).toEqual([]);
    // Back to laptops before the printers answer: theirs is dropped.
    getCategorySpecFacets.mockResolvedValueOnce({ specs: [{ key: 'cpu' }] });
    await store.loadSpecFacets('laptops');
    answerPrinters({ specs: [{ key: 'ppm' }] });
    await printers;
    expect(store.specFacets).toEqual([{ key: 'cpu' }]);
  });
});

describe('facets of the current category', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    searchProducts.mockReset();
  });

  it('hides the previous category’s facets while the next one loads', async () => {
    searchProducts.mockResolvedValueOnce({
      data: [],
      count: 3,
      facets: { manufacturers: { HP: 3 } },
    });
    const store = useProductsStore();
    await store.applyFilters({ category_id: 'printers' });
    expect(store.currentFacets?.manufacturers).toEqual({ HP: 3 });

    searchProducts.mockReturnValueOnce(new Promise(() => {}));
    void store.applyFilters({ category_id: 'laptops' });
    expect(store.currentFacets).toBeNull();
  });

  it('keeps them for another filter within the same category', async () => {
    searchProducts.mockResolvedValueOnce({
      data: [],
      count: 3,
      facets: { manufacturers: { HP: 3 } },
    });
    const store = useProductsStore();
    await store.applyFilters({ category_id: 'printers' });
    searchProducts.mockReturnValueOnce(new Promise(() => {}));
    void store.applyFilters({ manufacturer: 'HP' });
    expect(store.currentFacets?.manufacturers).toEqual({ HP: 3 });
  });
});

describe('categories', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('shares one request between concurrent loads (page and footer)', async () => {
    const { getCategories } = await import('@/api/products');
    const mocked = vi.mocked(getCategories);
    mocked.mockReset().mockResolvedValue({ data: [{ id: 'c1', name: 'A' }], count: 1 } as never);
    const store = useProductsStore();
    await Promise.all([store.loadCategories(), store.loadCategories()]);
    expect(mocked).toHaveBeenCalledTimes(1);
    expect(store.categories.map((c) => c.id)).toEqual(['c1']);
  });
});
