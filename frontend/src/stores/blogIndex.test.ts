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
    listBlogPosts.mockResolvedValue({ data: [], count: 3 });
    const store = useBlogIndexStore();
    await store.load(null, 50, 'fr');
    expect(store.error).toBe('page_not_found');
  });

  it('keeps the empty state for a blog without article', async () => {
    listBlogPosts.mockResolvedValue({ data: [], count: 0 });
    const store = useBlogIndexStore();
    await store.load(null, 1, 'fr');
    expect(store.error).toBeNull();
    expect(store.posts).toEqual([]);
  });

  it('clears the previous list at once for another kind or page, keeps it for a language switch', async () => {
    const guides = [{ slug: 'guide-a' }];
    listBlogPosts.mockResolvedValue({ data: guides, count: 1 });
    const store = useBlogIndexStore();
    await store.load('guide', 1, 'fr');

    // Same list, other language: the cards stay while it reloads.
    let resolve: (v: unknown) => void = () => {};
    listBlogPosts.mockReturnValueOnce(new Promise((r) => (resolve = r)));
    const english = store.load('guide', 1, 'en');
    expect(store.loading).toBe(true);
    expect(store.posts).toEqual(guides);
    resolve({ data: guides, count: 1 });
    await english;

    // Another kind: the previous cards go at once.
    listBlogPosts.mockReturnValueOnce(new Promise((r) => (resolve = r)));
    const news = store.load('actualite', 1, 'en');
    expect(store.loading).toBe(true);
    expect(store.posts).toEqual([]);
    expect(store.total).toBe(0);
    resolve({ data: [{ slug: 'news-a' }], count: 1 });
    await news;
    expect(store.posts).toEqual([{ slug: 'news-a' }]);

    // Another page of the same kind: same.
    listBlogPosts.mockReturnValueOnce(new Promise((r) => (resolve = r)));
    const second = store.load('actualite', 2, 'en');
    expect(store.posts).toEqual([]);
    resolve({ data: [{ slug: 'news-b' }], count: 2 });
    await second;
    expect(store.posts).toEqual([{ slug: 'news-b' }]);
  });

  it('does not let an older answer overwrite the list asked for last', async () => {
    let resolveFirst: (v: unknown) => void = () => {};
    listBlogPosts.mockReturnValueOnce(new Promise((r) => (resolveFirst = r)));
    listBlogPosts.mockResolvedValueOnce({ data: [{ slug: 'news-a' }], count: 1 });
    const store = useBlogIndexStore();
    const first = store.load('guide', 1, 'fr');
    await store.load('actualite', 1, 'fr');
    resolveFirst({ data: [{ slug: 'guide-a' }], count: 1 });
    await first;
    expect(store.posts).toEqual([{ slug: 'news-a' }]);
    expect(store.loadedKey).toBe('actualite|1|fr');
  });
});
