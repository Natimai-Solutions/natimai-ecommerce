import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';

const { getCategoryPages } = vi.hoisted(() => ({ getCategoryPages: vi.fn() }));
vi.mock('@/api/products', () => ({ getCategoryPages }));

import {
  CATEGORY_PAGES_TTL_MS,
  resetCategoryPagesCache,
  useCategoryPagesStore,
} from './categoryPages';

describe('category pages store', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    resetCategoryPagesCache();
    getCategoryPages.mockReset().mockResolvedValue([{ id: 'c1', modify_at: null }]);
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.useRealTimers();
  });

  it('loads once, concurrent calls included, and again after a failure', async () => {
    vi.stubEnv('SSR', false);
    getCategoryPages.mockRejectedValueOnce(new Error('down'));
    const store = useCategoryPagesStore();
    await Promise.all([store.load(), store.load()]);
    expect(getCategoryPages).toHaveBeenCalledTimes(1);
    expect(store.withProducts).toBeNull();

    await store.load();
    await store.load();
    expect(getCategoryPages).toHaveBeenCalledTimes(2);
    expect(store.withProducts).toEqual(['c1']);
  });

  it('reuses the list across server renders for a few minutes', async () => {
    vi.stubEnv('SSR', true);
    vi.useFakeTimers();
    await useCategoryPagesStore().load();
    setActivePinia(createPinia()); // the next request
    const next = useCategoryPagesStore();
    await next.load();
    expect(next.withProducts).toEqual(['c1']);
    expect(getCategoryPages).toHaveBeenCalledTimes(1);

    vi.advanceTimersByTime(CATEGORY_PAGES_TTL_MS);
    setActivePinia(createPinia());
    await useCategoryPagesStore().load();
    expect(getCategoryPages).toHaveBeenCalledTimes(2);
  });

  it('asks the API each time in the browser', async () => {
    vi.stubEnv('SSR', false);
    await useCategoryPagesStore().load();
    setActivePinia(createPinia());
    await useCategoryPagesStore().load();
    expect(getCategoryPages).toHaveBeenCalledTimes(2);
  });
});
