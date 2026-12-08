import { defineStore } from 'pinia';
import { ref } from 'vue';

import { getCategoryPages } from '@/api/products';

/** How long the server render reuses the list (`GET /category/sitemap` reads
 *  every category and groups the products: not on every page view). */
export const CATEGORY_PAGES_TTL_MS = 5 * 60 * 1000;

/** The server's copy, shared by every render of this process: the list is
 *  the same for every visitor and language (ids only). */
let serverCopy: { ids: string[]; at: number } | null = null;

/** Forget the server's copy (tests). */
export function resetCategoryPagesCache(): void {
  serverCopy = null;
}

async function fetchIds(): Promise<string[]> {
  if (import.meta.env.SSR) {
    if (serverCopy && Date.now() - serverCopy.at < CATEGORY_PAGES_TTL_MS) return serverCopy.ids;
    const ids = (await getCategoryPages()).map((entry) => entry.id);
    serverCopy = { ids, at: Date.now() };
    return ids;
  }
  return (await getCategoryPages()).map((entry) => entry.id);
}

/**
 * The ids of the categories whose catalogue page lists products, for the
 * footer's links (an empty page is never linked). Loaded during the server
 * render (from a copy kept a few minutes) and sent to the browser with the
 * page's state; null while unknown (not loaded yet, or the API failed: the
 * footer then lists none).
 */
export const useCategoryPagesStore = defineStore('categoryPages', () => {
  const withProducts = ref<string[] | null>(null);
  let pending: Promise<void> | null = null;

  async function load(): Promise<void> {
    if (withProducts.value) return;
    pending ??= fetchIds()
      .then((ids) => {
        withProducts.value = ids;
      })
      .catch(() => {
        withProducts.value = null;
      })
      .finally(() => {
        pending = null;
      });
    await pending;
  }

  return { withProducts, load };
});
