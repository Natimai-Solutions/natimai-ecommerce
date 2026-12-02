import { defineStore } from 'pinia';
import { ref } from 'vue';

import { getAiContentTypes, type AiContentType } from '@/api/ai';
import { setDescriptors } from '@/utils/aiDraft';

/**
 * What the AI help offers on each content type for the current user
 * (`GET /admin/ai/content-types`, lot 6), loaded once per session. Until it
 * is (or when the module is off), the forms fall back on the descriptors of
 * lots 1-5 (`DEFAULT_DESCRIPTORS`) and the AI buttons stay hidden.
 */
export const useAiContentTypesStore = defineStore('adminAiContentTypes', () => {
  const types = ref<AiContentType[]>([]);
  const loaded = ref(false);
  let loading: Promise<void> | null = null;

  function load(force = false): Promise<void> {
    if (loading && !force) return loading;
    loading = (async () => {
      try {
        types.value = await getAiContentTypes();
        setDescriptors(types.value);
        loaded.value = true;
      } catch {
        // Module off, no right, network: no AI button, nothing else breaks.
        types.value = [];
        loading = null;
      }
    })();
    return loading;
  }

  /** The descriptor of `entityType`: `null` when the server does not
   * offer it to this user, `undefined` while not loaded. */
  function descriptor(entityType: string): AiContentType | null | undefined {
    if (!loaded.value) return undefined;
    return types.value.find((t) => t.entity_type === entityType) ?? null;
  }

  function clear(): void {
    types.value = [];
    setDescriptors([]);
    loaded.value = false;
    loading = null;
  }

  return { types, loaded, load, descriptor, clear };
});
