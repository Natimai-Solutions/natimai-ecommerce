import { defineStore } from 'pinia';
import { ref } from 'vue';

import { getBrandDirectory, type BrandPage } from '@/api/brands';
import { apiErrorMessage } from '@/utils/errors';

/**
 * The brands the shop lists (`/marques`), in a store so that the server
 * render hands them to the browser (like the brand page). The catalogue
 * reads it too, to link a brand filter to its page.
 */
export const useBrandIndexStore = defineStore('brandIndex', () => {
  const brands = ref<BrandPage[]>([]);
  /** The error's message, null when loaded. */
  const error = ref<string | null>(null);
  const loading = ref(false);
  /** The language loaded: the summaries are translated. */
  const loadedLocale = ref<string | null>(null);
  let latest = 0;

  async function load(locale: string): Promise<void> {
    if (loadedLocale.value === locale && !error.value) return;
    const call = ++latest;
    loading.value = true;
    error.value = null;
    try {
      const found = await getBrandDirectory();
      if (call !== latest) return;
      brands.value = found;
      loadedLocale.value = locale;
    } catch (e) {
      if (call !== latest) return;
      brands.value = [];
      loadedLocale.value = null;
      error.value = apiErrorMessage(e) ?? 'unknown';
    } finally {
      if (call === latest) loading.value = false;
    }
  }

  return { brands, error, loading, loadedLocale, load };
});
