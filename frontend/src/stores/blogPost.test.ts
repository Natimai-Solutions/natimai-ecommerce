import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';

const { getBlogPost, getBlogPostPreview } = vi.hoisted(() => ({
  getBlogPost: vi.fn(),
  getBlogPostPreview: vi.fn(),
}));
vi.mock('@/api/blog', () => ({ getBlogPost, getBlogPostPreview }));
vi.mock('@/utils/errors', () => ({ apiErrorMessage: () => null }));

import { useBlogPostStore } from './blogPost';

const httpError = (status: number) => Object.assign(new Error('x'), { response: { status } });

describe('blog article store', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    getBlogPost.mockReset().mockResolvedValue({ id: 'p1', slug: 'quel-nas' });
    getBlogPostPreview.mockReset().mockResolvedValue({ id: 'p1', slug: 'quel-nas' });
  });

  it('does not load again on hydration, but does in another language', async () => {
    const store = useBlogPostStore();
    await store.load('quel-nas', 'fr'); // server render
    await store.load('quel-nas', 'fr'); // hydration
    expect(getBlogPost).toHaveBeenCalledTimes(1);
    await store.load('quel-nas', 'en');
    expect(getBlogPost).toHaveBeenCalledTimes(2);
    expect(store.preview).toBe(false);
  });

  it('says not_found on a 404 (the server render answers 404)', async () => {
    getBlogPost.mockRejectedValue(httpError(404));
    const store = useBlogPostStore();
    await store.load('brouillon', 'fr');
    expect(store.error).toBe('not_found');
    expect(store.post).toBeNull();
  });

  it('loads a preview after the public 404 of a draft, and flags an expired link', async () => {
    getBlogPost.mockRejectedValue(httpError(404));
    const store = useBlogPostStore();
    await store.load('quel-nas', 'fr');
    await store.loadPreview('quel-nas', 'tok', 'fr');
    expect(getBlogPostPreview).toHaveBeenCalledWith('quel-nas', 'tok');
    expect(store.error).toBeNull();
    expect(store.preview).toBe(true);
    expect(store.post?.id).toBe('p1');

    getBlogPostPreview.mockRejectedValue(httpError(401));
    await store.loadPreview('quel-nas', 'old', 'en');
    expect(store.error).toBe('preview');
    expect(store.post).toBeNull();
  });

  it('loads the public article again after an expired preview link', async () => {
    const store = useBlogPostStore();
    await store.load('quel-nas', 'fr'); // server render: the public article
    getBlogPostPreview.mockRejectedValue(httpError(401));
    await store.loadPreview('quel-nas', 'old', 'fr');
    expect(store.error).toBe('preview');
    // The page then asks for the public article: fetched again, not skipped.
    await store.load('quel-nas', 'fr');
    expect(getBlogPost).toHaveBeenCalledTimes(2);
    expect(store.error).toBeNull();
    expect(store.preview).toBe(false);
    expect(store.post?.id).toBe('p1');
  });

  it('never shows the previous article while another one loads', async () => {
    const store = useBlogPostStore();
    await store.load('quel-nas', 'fr');
    let resolve: (value: unknown) => void = () => undefined;
    getBlogPost.mockReturnValue(new Promise((r) => (resolve = r)));
    const pending = store.load('switch-gere', 'fr');
    expect(store.post).toBeNull();
    expect(store.loading).toBe(true);
    resolve({ id: 'p2', slug: 'switch-gere' });
    await pending;
    expect(store.post?.id).toBe('p2');

    // The same article in another language stays while it loads.
    getBlogPost.mockReturnValue(new Promise((r) => (resolve = r)));
    const english = store.load('switch-gere', 'en');
    expect(store.post?.id).toBe('p2');
    resolve({ id: 'p2', slug: 'switch-gere' });
    await english;
  });
});
