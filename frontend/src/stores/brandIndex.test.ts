import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';

const { getBrandDirectory } = vi.hoisted(() => ({ getBrandDirectory: vi.fn() }));
vi.mock('@/api/brands', () => ({ getBrandDirectory }));
vi.mock('@/utils/errors', () => ({ apiErrorMessage: () => null }));

import { useBrandIndexStore } from './brandIndex';

describe('brand index store', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    getBrandDirectory.mockReset().mockResolvedValue([{ id: 'b1', name: 'HP', slug: 'hp' }]);
  });

  it('loads once per language and again after a failure', async () => {
    const store = useBrandIndexStore();
    await store.load('fr');
    await store.load('fr'); // hydration, or the catalogue after the index
    expect(getBrandDirectory).toHaveBeenCalledTimes(1);
    expect(store.brands.map((b) => b.slug)).toEqual(['hp']);

    await store.load('en');
    expect(getBrandDirectory).toHaveBeenCalledTimes(2);

    getBrandDirectory.mockRejectedValueOnce(new Error('down'));
    await store.load('fr');
    expect(store.error).toBe('unknown');
    expect(store.brands).toEqual([]);
    await store.load('fr');
    expect(store.error).toBeNull();
    expect(getBrandDirectory).toHaveBeenCalledTimes(4);
  });
});
