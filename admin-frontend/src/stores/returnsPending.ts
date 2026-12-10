import { defineStore } from 'pinia';
import { ref } from 'vue';

import { countReturns } from '@/api/returns';

const POLL_MS = 5 * 60_000;

/** The returns waiting for the team (the « Retours » menu counter): to
 *  decide (`requested`), parcels to receive (`accepted`), received parcels to
 *  refund (`received`) and refunds to finish (`refundPending`), refreshed every
 *  five minutes while the back-office tab is visible, and after an action. */
export const useReturnsPendingStore = defineStore('adminReturnsPending', () => {
  const requested = ref(0);
  const accepted = ref(0);
  const received = ref(0);
  const refundPending = ref(0);
  let timer: ReturnType<typeof setInterval> | null = null;

  async function refresh(): Promise<void> {
    try {
      const counts = await countReturns();
      requested.value = counts.requested;
      accepted.value = counts.accepted;
      received.value = counts.received;
      refundPending.value = counts.refund_pending;
    } catch {
      // Network, role, module off: the badge just stays.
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
    requested.value = 0;
    accepted.value = 0;
    received.value = 0;
    refundPending.value = 0;
  }

  return { requested, accepted, received, refundPending, refresh, start, stop };
});
