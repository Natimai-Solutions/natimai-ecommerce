import { computed, onBeforeUnmount, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { apiErrorText } from '@app/utils';

import {
  AI_OPEN_STATUSES,
  acceptAiDraft,
  findOpenDraft,
  getAiEstimate,
  getAiGeneration,
  rejectAiDraft,
  requestAiDraft,
  type AiDraft,
  type AiEstimate,
  type AiGeneration,
  type AiWriteTask,
  AI_TASK_ENTITY,
} from '@/api/ai';
import { apiErrorCode, extractApiError } from '@/api/errors';
import { currentLocale } from '@/i18n/global';

const POLL_MS = 2000;
const POLL_MAX = 150; // 5 minutes

export type AiFields = Record<string, string | string[] | null>;

/**
 * One AI draft at a time for one kind of entity (a brand sheet, or the hook
 * of a « Notre sélection » line): ask, follow the generation, review, accept
 * or reject. Nothing is written without `accept` (the server checks again).
 * Error texts come from the shared catalogue, never from the server.
 */
export function useAiDraft(task: AiWriteTask) {
  const { t } = useI18n();

  /** The entity the current draft is about. */
  const target = ref<string | null>(null);
  const draft = ref<AiDraft | null>(null);
  const busy = ref(false);
  const accepting = ref(false);
  const canForce = ref(false);
  const insufficient = ref(false);
  const error = ref<string | null>(null);
  /** After an accept asking for it: the translation queued, or why not. */
  const translationQueued = ref(false);
  const translationError = ref<string | null>(null);
  const estimate = ref<AiEstimate | null>(null);
  /** Bumped by `reset`: a running poll stops. */
  let run = 0;

  const estimateText = computed(() => {
    const e = estimate.value;
    if (!e) return '';
    return t('ai.estimate', {
      cost: Number(e.estimated_usd).toFixed(2),
      spent: Number(Number(e.spent_usd) + Number(e.reserved_usd)).toFixed(2),
      budget: Number(e.budget_usd).toFixed(2),
    });
  });

  function reset() {
    run += 1;
    target.value = null;
    draft.value = null;
    busy.value = false;
    accepting.value = false;
    canForce.value = false;
    insufficient.value = false;
    error.value = null;
    translationQueued.value = false;
    translationError.value = null;
  }

  async function loadEstimate() {
    try {
      estimate.value = await getAiEstimate();
    } catch {
      estimate.value = null; // the generation itself reports the problem
    }
  }

  /** The draft waiting for `entityId`, if any. */
  async function loadOpen(entityId: string): Promise<AiDraft | null> {
    reset();
    target.value = entityId;
    const mine = run;
    try {
      const found = await findOpenDraft(AI_TASK_ENTITY[task], entityId, 'write');
      if (mine === run) draft.value = found;
      return found;
    } catch {
      return null;
    }
  }

  async function poll(start: AiGeneration, mine: number): Promise<AiGeneration | null> {
    let generation = start;
    for (let i = 0; i < POLL_MAX && AI_OPEN_STATUSES.has(generation.status); i += 1) {
      await new Promise((resolve) => setTimeout(resolve, POLL_MS));
      if (mine !== run) return null;
      generation = await getAiGeneration(generation.id);
    }
    return generation;
  }

  /**
   * Ask for a draft of `entityId` and wait for it. Resolves to the draft
   * written, or `null` (thin data, refusal, outage: `error` says why).
   */
  async function generate(
    entityId: string,
    options: { instructions?: string; humanFacts?: string; force?: boolean } = {},
  ): Promise<AiDraft | null> {
    run += 1;
    const mine = run;
    target.value = entityId;
    busy.value = true;
    error.value = null;
    try {
      const started = await requestAiDraft(task, {
        entity_id: entityId,
        instructions: options.instructions ?? null,
        human_facts: options.humanFacts ?? null,
        force: options.force ?? false,
      });
      const generation = await poll(started, mine);
      if (!generation || mine !== run) return null;
      insufficient.value = generation.status === 'insufficient_data';
      if (generation.status === 'succeeded' && generation.draft) {
        draft.value = generation.draft;
        canForce.value = false;
        return generation.draft;
      }
      error.value = insufficient.value
        ? t(task === 'brand_sheet' ? 'ai.insufficient_brand' : 'ai.insufficient')
        : (apiErrorText(generation.error_code, null, currentLocale()) ??
          generation.error_code ??
          t('common.network_error'));
      return null;
    } catch (err) {
      if (mine === run) error.value = extractApiError(err) ?? t('common.network_error');
      return null;
    } finally {
      if (mine === run) busy.value = false;
    }
  }

  /** Keep the fields given; resolves to them once written, else `null`.
   * `translate`: also queue the translation (its outcome in
   * `translationQueued` / `translationError`). */
  async function accept(
    fields: AiFields,
    force: boolean,
    translate = false,
  ): Promise<AiFields | null> {
    if (!draft.value) return null;
    accepting.value = true;
    error.value = null;
    translationQueued.value = false;
    translationError.value = null;
    try {
      const done = await acceptAiDraft(draft.value.id, fields, force, translate);
      translationQueued.value = !!done.translation_generation_id;
      translationError.value = done.translation_error
        ? (apiErrorText(done.translation_error, null, currentLocale()) ?? done.translation_error)
        : null;
      draft.value = null;
      canForce.value = false;
      return fields;
    } catch (err) {
      error.value = extractApiError(err) ?? t('common.network_error');
      canForce.value = apiErrorCode(err) === 'ai.draft.conflict';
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
    insufficient,
    error,
    translationQueued,
    translationError,
    estimate,
    estimateText,
    reset,
    loadEstimate,
    loadOpen,
    generate,
    accept,
    reject,
  };
}
