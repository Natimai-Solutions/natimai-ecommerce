import { defineStore } from 'pinia';
import { ref } from 'vue';

import { getPackPage, type PackPage } from '@/api/packs';
import { apiErrorMessage } from '@/utils/errors';

/**
 * The configuration page (lot D1), in a store so the server render hands it
 * to the browser (like the brand page): no second call, no hydration shift.
 */
export const usePackPageStore = defineStore('packPage', () => {
  const pack = ref<PackPage | null>(null);
  /** `not_found`, otherwise the error's message. */
  const error = ref<string | null>(null);
  const loading = ref(true);
  /** `slug|locale`: the texts are translated. */
  const loadedKey = ref<string | null>(null);
  let latest = 0;

  async function load(slug: string, locale: string): Promise<void> {
    const key = `${slug}|${locale}`;
    if (loadedKey.value === key && !loading.value && pack.value) return;
    const call = ++latest;
    // Another configuration: never show the previous one while this one
    // loads (the skeleton shows instead). The same one in another language
    // stays on screen meanwhile.
    // `loadedKey` (not a local variable) travels with the server render.
    if (pack.value && loadedKey.value?.split('|')[0] !== slug) {
      pack.value = null;
      loadedKey.value = null;
    }
    loading.value = true;
    error.value = null;
    try {
      const found = await getPackPage(slug);
      if (call !== latest) return;
      pack.value = found;
      loadedKey.value = key;
    } catch (e) {
      if (call !== latest) return;
      pack.value = null;
      loadedKey.value = null;
      const status = (e as { response?: { status?: number } }).response?.status;
      error.value = status === 404 ? 'not_found' : (apiErrorMessage(e) ?? 'unknown');
    } finally {
      if (call === latest) loading.value = false;
    }
  }

  return { pack, error, loading, loadedKey, load };
});
