import { defineStore } from 'pinia';
import { ref } from 'vue';

import { listBlogPosts, type BlogPostCard, type BlogPostKind } from '@/api/blog';
import { BLOG_PAGE_SIZE } from '@/utils/blog';
import { apiErrorMessage } from '@/utils/errors';

/**
 * The « Conseils » list (blog, lot 1), in a store so that the server render
 * hands it to the browser (like the brand page): no second call, no
 * hydration shift on a page made for search engines.
 */
export const useBlogIndexStore = defineStore('blogIndex', () => {
  const posts = ref<BlogPostCard[]>([]);
  const total = ref(0);
  /** `not_found` (module switched off), `page_not_found` (a page past the
   *  last one, while articles exist), otherwise the error's message. */
  const error = ref<string | null>(null);
  const loading = ref(true);
  /** `kind|page|locale`: the texts are translated. */
  const loadedKey = ref<string | null>(null);
  let latest = 0;

  async function load(kind: BlogPostKind | null, page: number, locale: string): Promise<void> {
    const list = `${kind ?? ''}|${page}`;
    const key = `${list}|${locale}`;
    if (loadedKey.value === key && !loading.value && !error.value) return;
    const call = ++latest;
    // Another kind or page: never show the previous list's cards (nor its
    // total in the pagination) under the new chip while it loads — the
    // skeleton shows instead. The same list in another language stays.
    if (loadedKey.value !== null && !loadedKey.value.startsWith(`${list}|`)) {
      posts.value = [];
      total.value = 0;
      loadedKey.value = null;
    }
    loading.value = true;
    error.value = null;
    try {
      const found = await listBlogPosts({ kind, page, size: BLOG_PAGE_SIZE });
      if (call !== latest) return;
      posts.value = found.items;
      total.value = found.total;
      loadedKey.value = key;
      // A page past the last one is not « no article yet ».
      if (page > 1 && !found.items.length && found.total > 0) error.value = 'page_not_found';
    } catch (e) {
      if (call !== latest) return;
      posts.value = [];
      total.value = 0;
      loadedKey.value = null;
      const status = (e as { response?: { status?: number } }).response?.status;
      error.value = status === 404 ? 'not_found' : (apiErrorMessage(e) ?? 'unknown');
    } finally {
      if (call === latest) loading.value = false;
    }
  }

  return { posts, total, error, loading, loadedKey, load };
});
