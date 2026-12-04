import { onBeforeUnmount, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { apiErrorText } from '@app/utils';

import {
  AI_OPEN_STATUSES,
  acceptAiDraft,
  findOpenDraft,
  getAiGeneration,
  rejectAiDraft,
  requestAiTranslation,
  type AiDraft,
  type AiEntityType,
} from '@/api/ai';
import { apiErrorCode, extractApiError } from '@/api/errors';
import { currentLocale } from '@/i18n/global';

import type { AiFields } from './useAiDraft';

const POLL_MS = 2000;
const POLL_MAX = 150; // 5 minutes

/**
 * The AI translation (lot 4) of one entity: the draft waiting for review
 * (« généré, à relire »), ask for one, accept or reject it. The same surface
 * as `useAiDraft`, so a review dialog shows either. Accepting a translation
 * whose source changed is refused by the server (`ai.draft.conflict`): ask
 * for another one, never force it.
 */
export function useAiTranslation(entityType: AiEntityType) {
  const { t } = useI18n();

  const target = ref<string | null>(null);
  const draft = ref<AiDraft | null>(null);
  const busy = ref(false);
  const accepting = ref(false);
  /** Never offered: a translation of an older source cannot be forced. */
  const canForce = ref(false);
  const error = ref<string | null>(null);
  let run = 0;

  function reset() {
    run += 1;
    target.value = null;
    draft.value = null;
    busy.value = false;
    accepting.value = false;
    error.value = null;
  }

  /** The translation waiting for `entityId`, if any (with its source). */
  async function loadOpen(entityId: string): Promise<AiDraft | null> {
    reset();
    target.value = entityId;
    const mine = run;
    try {
      const found = await findOpenDraft(entityType, entityId, 'translate');
      if (mine === run) draft.value = found;
      return found;
    } catch {
      return null;
    }
  }

  /** Ask for a translation of `entityId` and wait for its draft. */
  async function generate(
    entityId: string,
    options: { instructions?: string } = {},
  ): Promise<AiDraft | null> {
    run += 1;
    const mine = run;
    target.value = entityId;
    busy.value = true;
    error.value = null;
    try {
      let generation = await requestAiTranslation(entityType, entityId, {
        instructions: options.instructions ?? null,
      });
      for (let i = 0; i < POLL_MAX && AI_OPEN_STATUSES.has(generation.status); i += 1) {
        await new Promise((resolve) => setTimeout(resolve, POLL_MS));
        if (mine !== run) return null;
        generation = await getAiGeneration(generation.id);
      }
      if (mine !== run) return null;
      if (generation.status === 'succeeded' && generation.draft) {
        draft.value = await findOpenDraft(entityType, entityId, 'translate');
        return draft.value;
      }
      error.value =
        apiErrorText(generation.error_code, null, currentLocale()) ??
        generation.error_code ??
        t('common.network_error');
      return null;
    } catch (err) {
      if (mine === run) error.value = extractApiError(err) ?? t('common.network_error');
      return null;
    } finally {
      if (mine === run) busy.value = false;
    }
  }

  /** Keep the fields given; resolves to them once written, else `null`. */
  async function accept(fields: AiFields): Promise<AiFields | null> {
    if (!draft.value) return null;
    accepting.value = true;
    error.value = null;
    try {
      await acceptAiDraft(draft.value.id, fields, false);
      draft.value = null;
      return fields;
    } catch (err) {
      error.value = extractApiError(err) ?? t('common.network_error');
      return null;
    } finally {
      accepting.value = false;
    }
  }

  async function reject(): Promise<boolean> {
    if (!draft.value) return false;
    accepting.value = true;
    error.value = null;
    try {
      await rejectAiDraft(draft.value.id);
      draft.value = null;
      return true;
    } catch (err) {
      // Already settled elsewhere (the review queue, another tab): it is out
      // of the way, which is what rejecting wanted.
      if (apiErrorCode(err) === 'ai.draft.closed') {
        draft.value = null;
        return true;
      }
      error.value = extractApiError(err) ?? t('common.network_error');
      return false;
    } finally {
      accepting.value = false;
    }
  }

  onBeforeUnmount(() => {
    run += 1;
  });

  return {
    target,
    draft,
    busy,
    accepting,
    canForce,
    error,
    reset,
    loadOpen,
    generate,
    accept,
    reject,
  };
}
