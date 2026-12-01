import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';

const { listBlogPosts } = vi.hoisted(() => ({ listBlogPosts: vi.fn() }));
vi.mock('@/api/blog', () => ({ listBlogPosts }));
vi.mock('@/utils/errors', () => ({ apiErrorMessage: () => null }));

import { useBlogIndexStore } from './blogIndex';

describe('blog list store', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    listBlogPosts.mockReset();
  });

  it('says a page past the last one does not exist, not « no article yet »', async () => {
    listBlogPosts.mockResolvedValue({ items: [], total: 3 });
    const store = useBlogIndexStore();
    await store.load(null, 50, 'fr');
    expect(store.error).toBe('page_not_found');
  });

  it('keeps the empty state for a blog without article', async () => {
    listBlogPosts.mockResolvedValue({ items: [], total: 0 });
    const store = useBlogIndexStore();
    await store.load(null, 1, 'fr');
    expect(store.error).toBeNull();
    expect(store.posts).toEqual([]);
  });
});
