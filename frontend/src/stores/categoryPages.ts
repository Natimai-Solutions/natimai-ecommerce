import { defineStore } from 'pinia';
import { ref } from 'vue';

import { getCategoryPages } from '@/api/products';

/**
 * The ids of the categories whose catalogue page lists products, for the
 * footer's links (an empty page is never linked). Loaded once, during the
 * server render, and sent to the browser with the page's state; null while
 * unknown (not loaded yet, or the API failed: the footer then lists none).
 */
export const useCategoryPagesStore = defineStore('categoryPages', () => {
  const withProducts = ref<string[] | null>(null);
  let pending: Promise<void> | null = null;

  async function load(): Promise<void> {
    if (withProducts.value) return;
    pending ??= getCategoryPages()
      .then((entries) => {
        withProducts.value = entries.map((entry) => entry.id);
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
