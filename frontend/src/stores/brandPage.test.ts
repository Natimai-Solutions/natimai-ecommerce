import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';

const { getBrandPage, searchProducts, accessToken } = vi.hoisted(() => ({
  getBrandPage: vi.fn(),
  searchProducts: vi.fn(),
  accessToken: { value: null as string | null },
}));
vi.mock('@/api/brands', () => ({ getBrandPage }));
vi.mock('@/api/products', () => ({ searchProducts }));
vi.mock('@/boot/api', () => ({ accessToken }));
vi.mock('@/utils/errors', () => ({ apiErrorMessage: () => null }));

import { useBrandPageStore } from './brandPage';

describe('brand page: prices of whoever is signed in (finding #15)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    getBrandPage.mockReset().mockResolvedValue({ id: 'b1', highlights: [] });
    searchProducts.mockReset().mockResolvedValue({ data: [], count: 0 });
    accessToken.value = null;
  });

  it('loads again once a customer is signed in, and after signing out', async () => {
    const store = useBrandPageStore();
    await store.load('hp', 'fr'); // the anonymous server render
    await store.load('hp', 'fr'); // hydration: nothing new
    expect(getBrandPage).toHaveBeenCalledTimes(1);

    accessToken.value = 'token';
    await store.load('hp', 'fr');
    expect(getBrandPage).toHaveBeenCalledTimes(2);

    accessToken.value = null;
    await store.load('hp', 'fr');
    expect(getBrandPage).toHaveBeenCalledTimes(3);
  });

  it('loads again when another account signs in without signing out', async () => {
    const as = (sub: string) => `h.${btoa(JSON.stringify({ sub }))}.s`;
    const store = useBrandPageStore();
    accessToken.value = as('user-1');
    await store.load('hp', 'fr');
    accessToken.value = as('user-1'); // refreshed: the same customer
    await store.load('hp', 'fr');
    expect(getBrandPage).toHaveBeenCalledTimes(1);

    accessToken.value = as('user-2');
    await store.load('hp', 'fr');
    expect(getBrandPage).toHaveBeenCalledTimes(2);
  });
});

describe('brand page: switching brands', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    searchProducts.mockReset().mockResolvedValue({ data: [{ id: 'p' }], count: 1 });
    accessToken.value = null;
  });

  it('drops the previous brand while the next one loads', async () => {
    getBrandPage.mockReset().mockResolvedValueOnce({ id: 'hp', highlights: [] });
    const store = useBrandPageStore();
    await store.load('hp', 'fr');
    expect(store.brand?.id).toBe('hp');

    let answer: (value: unknown) => void = () => {};
    getBrandPage.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    const next = store.load('qnap', 'fr');
    expect(store.brand).toBeNull();
    expect(store.products).toEqual([]);
    expect(store.loading).toBe(true);

    answer({ id: 'qnap', highlights: [] });
    await next;
    expect(store.brand?.id).toBe('qnap');
  });

  it('keeps the same brand on screen while it reloads for another language', async () => {
    getBrandPage.mockReset().mockResolvedValueOnce({ id: 'hp', highlights: [] });
    const store = useBrandPageStore();
    await store.load('hp', 'fr');

    let answer: (value: unknown) => void = () => {};
    getBrandPage.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    const next = store.load('hp', 'en');
    expect(store.brand?.id).toBe('hp');

    answer({ id: 'hp', highlights: [] });
    await next;
    expect(store.brand?.id).toBe('hp');
  });

  it('keeps the page of the server render while a signed-in customer gets their prices', async () => {
    getBrandPage.mockReset().mockResolvedValueOnce({ id: 'hp', highlights: [] });
    const store = useBrandPageStore();
    await store.load('hp', 'fr'); // anonymous server render

    accessToken.value = 'token';
    let answer: (value: unknown) => void = () => {};
    getBrandPage.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    const next = store.load('hp', 'fr');
    expect(store.brand?.id).toBe('hp');
    expect(store.products).toHaveLength(1);

    answer({ id: 'hp', highlights: [] });
    await next;
  });
});

describe('brand page: the product list', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    getBrandPage.mockReset().mockResolvedValue({ id: 'b1', highlights: [] });
    searchProducts.mockReset().mockResolvedValue({ data: [], count: 0 });
    accessToken.value = null;
  });

  it('asks the search for no facets: the page shows no filter', async () => {
    await useBrandPageStore().load('hp', 'fr');
    expect(searchProducts).toHaveBeenCalledWith(
      expect.objectContaining({ brand_id: 'b1', with_facets: false }),
    );
  });
});
