import { defineStore } from 'pinia';
import { ref } from 'vue';

import { countRestock } from '@/api/inventory';

const POLL_MS = 5 * 60_000;

/** Products to restock (the « Inventaire » menu counter), refreshed every
 *  five minutes while the back-office tab is visible, and after an
 *  adjustment of the stock. */
export const useRestockPendingStore = defineStore('adminRestockPending', () => {
  const count = ref(0);
  let timer: ReturnType<typeof setInterval> | null = null;

  async function refresh(): Promise<void> {
    try {
      count.value = await countRestock();
    } catch {
      // Network, role: the badge just stays.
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
