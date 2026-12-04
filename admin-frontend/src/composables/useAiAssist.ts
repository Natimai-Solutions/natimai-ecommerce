import { computed, onBeforeUnmount, reactive, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { apiErrorText } from '@app/utils';

import {
  acceptAiDraft,
  findOpenDraft,
  getAiEstimate,
  getAiGeneration,
  previewAiAssist,
  rejectAiDraft,
  requestAiAssist,
  type AiAdvice,
  type AiDraft,
  type AiEstimate,
  type AiGeneration,
  type AiPreview,
} from '@/api/ai';
import { apiErrorCode, extractApiError } from '@/api/errors';
import { currentLocale } from '@/i18n/global';
import {
  AI_RUNNING,
  adviseBody,
  fillBody,
  insufficientKey,
  pollGeneration,
  type AdviseOptions,
  type FillOptions,
} from '@/utils/aiAssist';

export type AiFields = Record<string, string | string[] | null>;

/**
 * The AI help of one content type (lot 6), whatever the type: ask for a
 * draft (`fill`: reviewed field by field, nothing written without
 * `accept`, which the server checks again) or for an advice (`advise`: the
 * answer only goes back to the form). One request at a time; a new one, a
 * `reset` or the component going stops the poll of the previous one.
 * Error texts come from the shared catalogue, never from the server.
 */
export function useAiAssist(entityType: string) {
  const i18n = useI18n();
  const t = i18n.t;

  /** The entity the current draft is about. */
  const target = ref<string | null>(null);
  const draft = ref<AiDraft | null>(null);
  const advice = ref<AiAdvice | null>(null);
  const busy = ref(false);
  const accepting = ref(false);
  const canForce = ref(false);
  const insufficient = ref(false);
  const error = ref<string | null>(null);
  /** After an accept asking for it: the translation queued, or why not. */
  const translationQueued = ref(false);
  const translationError = ref<string | null>(null);
  const estimate = ref<AiEstimate | null>(null);
  const preview = ref<AiPreview | null>(null);
  /** What the panel of a fill holds (kept while it closes and opens). */
  const inputs = reactive({ instructions: '', humanFacts: '', force: false });
  /** Bumped by `reset`, by each request and on unmount: a running poll stops. */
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

  function codeText(code: string | null | undefined): string | null {
    return code ? (apiErrorText(code, null, currentLocale()) ?? code) : null;
  }

  function reset() {
    run += 1;
    target.value = null;
    draft.value = null;
    advice.value = null;
    preview.value = null;
    busy.value = false;
    accepting.value = false;
    canForce.value = false;
    insufficient.value = false;
    error.value = null;
    translationQueued.value = false;
    translationError.value = null;
    inputs.instructions = '';
    inputs.humanFacts = '';
    inputs.force = false;
  }

  async function loadEstimate() {
    try {
      estimate.value = await getAiEstimate();
    } catch {
      estimate.value = null; // the generation itself reports the problem
    }
  }

  /** What a fill would send and cost (nothing journaled); `null` on error. */
  async function loadPreview(entityId: string, options: FillOptions = {}) {
    try {
      preview.value = await previewAiAssist(fillBody(entityType, entityId, options));
    } catch {
      preview.value = null;
    }
    return preview.value;
  }

  /** What an advice would send and cost (the images it reads, their
   * tokens); `null` on error. */
  async function loadAdvicePreview(entityId: string, options: AdviseOptions) {
    try {
      preview.value = await previewAiAssist(adviseBody(entityType, entityId, options));
    } catch {
      preview.value = null;
    }
    return preview.value;
  }

  /** The draft waiting for `entityId`, if any. */
  async function loadOpen(entityId: string): Promise<AiDraft | null> {
    reset();
    target.value = entityId;
    const mine = run;
    try {
      const found = await findOpenDraft(entityType, entityId, 'write');
      if (mine === run) draft.value = found;
      return found;
    } catch {
      return null;
    }
  }

  async function follow(started: AiGeneration, mine: number): Promise<AiGeneration | null> {
    const generation = await pollGeneration(started, getAiGeneration, () => mine !== run);
    return generation && mine === run ? generation : null;
  }

  /**
   * Ask for a draft of `entityId` and wait for it. Resolves to the draft
   * written, or `null` (thin data, refusal, outage: `error` says why).
   */
  async function generate(entityId: string, options: FillOptions = {}): Promise<AiDraft | null> {
    run += 1;
    const mine = run;
    target.value = entityId;
    busy.value = true;
    error.value = null;
    try {
      const started = await requestAiAssist(fillBody(entityType, entityId, options));
      const generation = await follow(started, mine);
      if (!generation) return null;
      insufficient.value = generation.status === 'insufficient_data';
      if (generation.status === 'succeeded' && generation.draft) {
        draft.value = generation.draft;
        canForce.value = false;
        return generation.draft;
      }
      error.value = insufficient.value
        ? t(insufficientKey(entityType, (key) => i18n.te(key)))
        : (codeText(generation.error_code) ?? t('common.network_error'));
      return null;
    } catch (err) {
      if (mine === run) error.value = extractApiError(err) ?? t('common.network_error');
      return null;
    } finally {
      if (mine === run) busy.value = false;
    }
  }

  /**
   * Ask for an advice on `entityId` and wait for it. Resolves to the
   * answer, or `null` (`error` says why). `tooLongKey`: the text shown when
   * the answer takes longer than the poll waits.
   */
  async function advise(
    entityId: string,
    options: AdviseOptions,
    tooLongKey = 'common.network_error',
  ): Promise<AiAdvice | null> {
    run += 1;
    const mine = run;
    target.value = entityId;
    busy.value = true;
    error.value = null;
    advice.value = null;
    try {
      const started = await requestAiAssist(adviseBody(entityType, entityId, options));
      const generation = await follow(started, mine);
      if (!generation) return null;
      if (generation.status === 'succeeded' && generation.advice) {
        advice.value = generation.advice;
        return generation.advice;
      }
      error.value =
        codeText(generation.error_code) ??
        t(AI_RUNNING.has(generation.status) ? tooLongKey : 'common.network_error');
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
      translationError.value = codeText(done.translation_error);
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

  /** Stop following the current request (the panel closed). */
  function stop() {
    run += 1;
    busy.value = false;
  }

  onBeforeUnmount(() => {
    run += 1;
  });

  return {
    entityType,
    target,
    draft,
    advice,
    busy,
    accepting,
    canForce,
    insufficient,
    error,
    translationQueued,
    translationError,
    estimate,
    estimateText,
    preview,
    inputs,
    reset,
    stop,
    loadEstimate,
    loadPreview,
    loadAdvicePreview,
    loadOpen,
    generate,
    advise,
    accept,
    reject,
  };
}

export type AiAssist = ReturnType<typeof useAiAssist>;
