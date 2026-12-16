import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';

const http = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() }));
vi.mock('@/boot/api', () => ({ http }));
vi.mock('@/i18n/global', () => ({ gt: (key: string) => key, currentLocale: () => 'fr' }));

import type { ProductPublic } from '@/api/products';
import { useProductsStore } from './products';

const product = (id: string, active = true) =>
  ({ id, name: id, is_admin_active: active }) as unknown as ProductPublic;

describe('products list', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    for (const verb of Object.values(http)) verb.mockReset();
  });

  it('asks for the filtered page, repeated filters as repeated parameters', async () => {
    http.get.mockResolvedValue({ data: [product('p1')], count: 40 });
    const store = useProductsStore();
    store.page = 2;
    store.search = ' laptop ';
    store.activeFilter = 'hidden';
    store.contentFilters = ['ai_draft', 'raw_title'];

    await store.fetchPage();

    const [url, config] = http.get.mock.calls[0] as [string, { params: URLSearchParams }];
    expect(url).toBe('/product/');
    expect(config.params.toString()).toBe(
      'skip=25&limit=25&include_archived=true&status=hidden&search=laptop' +
        '&content=ai_draft&content=raw_title',
    );
    expect(store.items.map((p) => p.id)).toEqual(['p1']);
    expect(store.totalCount).toBe(40);
    expect(store.error).toBeNull();
  });

  it('shows the fallback text when the list cannot be loaded', async () => {
    http.get.mockRejectedValue(new Error('Network Error'));
    const store = useProductsStore();

    await store.fetchPage();

    expect(store.error).toBe('common.load_failed');
    expect(store.loading).toBe(false);
  });

  it('switches a product off, then reads the list again', async () => {
    http.put.mockResolvedValue({});
    http.get.mockResolvedValue({ data: [], count: 0 });
    const store = useProductsStore();
    const row = product('p1');

    await store.toggleActive(row);

    expect(http.put).toHaveBeenCalledWith('/product/p1', { is_admin_active: false });
    expect(row.is_admin_active).toBe(false);
    expect(http.get).toHaveBeenCalledTimes(1);
    expect(store.togglingIds.size).toBe(0);
  });
});
