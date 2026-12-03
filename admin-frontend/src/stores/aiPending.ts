import { defineStore } from 'pinia';
import { ref } from 'vue';

import { countPendingDrafts } from '@/api/ai';

const POLL_MS = 60_000;

/** AI drafts waiting for review (the menu counter), refreshed every minute
 *  while the back-office tab is visible, and right after a review. */
export const useAiPendingStore = defineStore('adminAiPending', () => {
  const count = ref(0);
  let timer: ReturnType<typeof setInterval> | null = null;

  async function refresh(): Promise<void> {
    try {
      count.value = await countPendingDrafts();
    } catch {
      // Module switched off, key missing, network: the badge just stays.
    }
  }

  function start(): void {
    if (timer !== null) return;
    void refresh();
    timer = setInterval(() => {
      if (document.visibilityState === 'visible') void refresh();
    }, POLL_MS);
  }

  function stop(): void {
    if (timer !== null) clearInterval(timer);
    timer = null;
    count.value = 0;
  }

  return { count, refresh, start, stop };
});
