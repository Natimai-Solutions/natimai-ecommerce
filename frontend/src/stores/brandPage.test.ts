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
