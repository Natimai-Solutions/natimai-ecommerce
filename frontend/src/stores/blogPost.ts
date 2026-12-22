import { defineStore } from 'pinia';
import { ref } from 'vue';
import { apiErrorStatus } from '@app/utils';

import { getBlogPost, getBlogPostPreview, type BlogPost } from '@/api/blog';
import { apiErrorMessage } from '@/utils/errors';

/**
 * An article page (blog, lot 1), in a store so that the server render hands
 * it to the browser (like the configuration page). The products and
 * configurations it cites are loaded by the page in the browser: their
 * prices are the visitor's.
 */
export const useBlogPostStore = defineStore('blogPost', () => {
  const post = ref<BlogPost | null>(null);
  /** `not_found` (missing, unpublished, module off), `preview` (the preview
   *  link expired), otherwise the error's message. */
  const error = ref<string | null>(null);
  const loading = ref(true);
  /** Shown through the admin's preview link (never by the server render). */
  const preview = ref(false);
  /** `slug|locale` (`preview|slug|locale` for a preview): the texts are translated. */
  const loadedKey = ref<string | null>(null);
  let latest = 0;

  async function fetch(
    key: string,
    slug: string,
    request: () => Promise<BlogPost>,
    isPreview: boolean,
  ) {
    if (loadedKey.value === key && !loading.value && post.value) return;
    const call = ++latest;
    // Another article: never show the previous one (title, body, cited
    // products, meta) under the new address while it loads — the skeleton
    // shows instead. The same article in another language stays meanwhile.
    if (post.value && post.value.slug !== slug) {
      post.value = null;
      loadedKey.value = null;
    }
    loading.value = true;
    error.value = null;
    try {
      const found = await request();
      if (call !== latest) return;
      post.value = found;
      preview.value = isPreview;
      loadedKey.value = key;
    } catch (e) {
      if (call !== latest) return;
      post.value = null;
      preview.value = isPreview;
      loadedKey.value = null;
      const status = apiErrorStatus(e);
      if (isPreview && status === 401) error.value = 'preview';
      else if (status === 404) error.value = 'not_found';
      else error.value = apiErrorMessage(e) ?? 'unknown';
    } finally {
      if (call === latest) loading.value = false;
    }
  }

  /** A visible article. */
  async function load(slug: string, locale: string): Promise<void> {
    await fetch(`${slug}|${locale}`, slug, () => getBlogPost(slug), false);
  }

  /** The article as it will look, with the admin's preview token. */
  async function loadPreview(slug: string, token: string, locale: string): Promise<void> {
    await fetch(`preview|${slug}|${locale}`, slug, () => getBlogPostPreview(slug, token), true);
  }

  return { post, error, loading, preview, loadedKey, load, loadPreview };
});
