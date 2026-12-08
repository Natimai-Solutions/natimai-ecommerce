<template>
  <div class="ai-compare" data-testid="ai-draft-compare">
    <AppNotice v-if="draft.facts_changed" tone="warning" dense>
      {{ translating ? $t('ai.translation.source_changed') : $t('ai.facts_changed') }}
    </AppNotice>
    <p v-if="translating" class="admin-hint q-mb-none">
      {{ $t('ai.translation.review_hint', { lang: draft.lang.toUpperCase() }) }}
    </p>
    <AppNotice v-if="sheetSuspicious" tone="warning" dense>
      {{ $t('ai.warning.source_suspicious') }}
    </AppNotice>
    <AppNotice v-if="webUnavailable" tone="info" dense data-testid="ai-web-unavailable">
      {{ $t('ai.warning.web_unavailable') }}
    </AppNotice>

    <p class="admin-hint q-mb-sm">{{ meta }}</p>

    <article
      v-for="review in reviews"
      :key="review.field"
      class="ai-compare__field"
      :class="{ 'ai-compare__field--ignored': review.choice === 'ignore' }"
      :data-testid="`ai-field-${review.field}`"
    >
      <header class="ai-compare__head">
        <h4 class="ai-compare__title">{{ fieldLabel(review.field) }}</h4>
        <q-btn-toggle
          v-model="review.choice"
          dense
          no-caps
          unelevated
          toggle-color="primary"
          :options="[
            { label: $t('ai.keep'), value: 'keep' },
            { label: $t('ai.ignore'), value: 'ignore' },
          ]"
        />
        <q-btn
          flat
          dense
          no-caps
          icon="ph:pencil-simple"
          :label="$t('ai.edit')"
          :disable="review.choice === 'ignore'"
          @click="editing[review.field] = !editing[review.field]"
        />
      </header>

      <div class="ai-compare__columns" :class="{ 'ai-compare__columns--three': translating }">
        <div v-if="translating" class="ai-compare__col ai-compare__col--source">
          <span class="ai-compare__caption">{{ $t('ai.translation.source') }}</span>
          <ul v-if="review.field === 'features'" class="ai-compare__list">
            <li v-for="(line, i) in textToFeatures(review.source ?? '')" :key="i">{{ line }}</li>
          </ul>
          <p v-else class="ai-compare__text">
            {{ shown(review.field, review.source ?? '') || $t('ai.empty') }}
          </p>
        </div>
        <div class="ai-compare__col">
          <span class="ai-compare__caption">{{ $t('ai.current') }}</span>
          <p class="ai-compare__text">
            {{ shown(review.field, review.current) || $t('ai.empty') }}
          </p>
        </div>
        <div class="ai-compare__col">
          <span class="ai-compare__caption">{{ $t('ai.proposed') }}</span>
          <q-input
            v-if="editing[review.field]"
            v-model="review.text"
            :type="isSingleLine(review.field, draft.entity_type) ? 'text' : 'textarea'"
            autogrow
            outlined
            dense
            :counter="!!review.limit && review.field !== 'features'"
            :maxlength="review.field === 'features' ? undefined : review.limit"
          />
          <ul v-else-if="review.field === 'features'" class="ai-compare__list">
            <li v-for="(line, i) in textToFeatures(review.text)" :key="i">{{ line }}</li>
          </ul>
          <p v-else class="ai-compare__text">{{ shown(review.field, review.text) }}</p>
        </div>
      </div>

      <ul v-if="warningsOf(draft.warnings, review.field).length" class="ai-compare__warnings">
        <li
          v-for="(w, i) in warningsOf(draft.warnings, review.field)"
          :key="i"
          :class="w.blocking ? 'ai-compare__warn--blocking' : 'ai-compare__warn--soft'"
        >
          <q-icon :name="w.blocking ? 'ph:prohibit' : 'ph:warning'" />
          {{ warningText(w) }}
        </li>
      </ul>
      <p v-if="isBlocked(review, draft.warnings)" class="ai-compare__warn--blocking q-mb-none">
        {{ $t('ai.blocked') }}
      </p>
      <p v-if="overLimit(review)" class="ai-compare__warn--blocking q-mb-none">
        {{ $t('ai.over_limit', { n: overLimit(review) }) }}
      </p>
    </article>

    <section v-if="draft.missing_facts.length" class="ai-compare__missing">
      <h4 class="ai-compare__title">{{ $t('ai.missing_facts') }}</h4>
      <p class="admin-hint q-mb-xs">
        {{ withFacts ? $t('ai.missing_facts_hint_add') : $t('ai.missing_facts_hint') }}
      </p>
      <ul>
        <li v-for="(fact, i) in draft.missing_facts" :key="i">{{ fact }}</li>
      </ul>
    </section>

    <section v-if="draft.facts?.length" class="ai-compare__facts">
      <q-expansion-item dense :label="$t('ai.facts_used')" icon="ph:list-checks">
        <ul>
          <li v-for="fact in draft.facts" :key="fact.id">
            <strong>{{ fact.id }}</strong> {{ fact.label }} : {{ fact.value }}
            <a
              v-if="fact.source === 'web' && fact.url"
              :href="fact.url"
              target="_blank"
              rel="noopener noreferrer"
              class="ai-compare__source"
              >{{ $t('ai.fact_source') }}</a
            >
          </li>
        </ul>
      </q-expansion-item>
    </section>

    <div class="ai-compare__regen">
      <div class="ai-compare__regen-inputs col">
        <q-input
          v-model="regenInstructions"
          type="textarea"
          autogrow
          :label="$t('ai.regenerate_hint')"
          :hint="withFacts ? $t('ai.instructions_help') : undefined"
          outlined
          dense
          maxlength="1000"
          data-testid="ai-regen-instructions"
        />
        <q-input
          v-if="withFacts"
          v-model="regenFacts"
          type="textarea"
          autogrow
          :label="$t('ai.human_facts')"
          outlined
          dense
          maxlength="2000"
          data-testid="ai-regen-facts"
        />
      </div>
      <q-btn
        flat
        no-caps
        icon="ph:arrows-clockwise"
        :label="$t('ai.regenerate')"
        :disable="busy"
        data-testid="ai-regenerate"
        @click="regenerate"
      />
    </div>

    <div class="ai-compare__actions">
      <q-checkbox
        v-if="offerTranslation"
        v-model="alsoTranslate"
        dense
        class="ai-compare__translate"
        :label="$t('ai.translation.also_propose')"
        data-testid="ai-also-translate"
      />
      <q-btn
        flat
        no-caps
        color="negative"
        :label="$t('ai.reject')"
        :disable="busy"
        data-testid="ai-reject"
        @click="emit('reject')"
      />
      <q-btn
        v-if="canForce && !translating"
        outline
        no-caps
        color="warning"
        :label="$t('ai.accept_force')"
        :disable="busy || !accepting"
        @click="emit('accept', acceptPayload(reviews), true, wantsTranslation)"
      />
      <q-btn
        unelevated
        no-caps
        color="primary"
        :label="$t('ai.accept')"
        :loading="busy"
        :disable="!accepting"
        data-testid="ai-accept"
        @click="emit('accept', acceptPayload(reviews), false, wantsTranslation)"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppNotice from '@app/ui/AppNotice.vue';
import { intlLocale } from '@app/utils';

import type { AiDraft, AiDraftWarning } from '@/api/ai';
import {
  acceptPayload,
  canAccept,
  initialReviews,
  isBlocked,
  isHtmlField,
  isSingleLine,
  overLimit,
  textToFeatures,
  warningsOf,
  type AiDraftField,
  type FieldReview,
} from '@/utils/aiDraft';

const props = defineProps<{
  draft: AiDraft;
  busy?: boolean;
  /** The last accept hit a conflict: offer to replace anyway. */
  canForce?: boolean;
  fieldLabel: (field: string) => string;
  /** Offer « also propose the translation » (ticked by default) on a
   * writing draft; the parent passes it on to the accept call. */
  translatable?: boolean;
  /** The new proposal may take facts to add (H lines): a writing draft. */
  withFacts?: boolean;
}>();
const emit = defineEmits<{
  accept: [fields: Record<string, string | string[] | null>, force: boolean, translate: boolean];
  reject: [];
  /** ``humanFacts`` is given only with ``withFacts``. */
  regenerate: [instructions: string, humanFacts?: string];
}>();

const { t } = useI18n();

const reviews = ref<FieldReview[]>([]);
const editing = reactive<Record<string, boolean>>({});
const regenInstructions = ref('');
const regenFacts = ref('');
const alsoTranslate = ref(true);

/** A translation draft: the source texts are shown beside it. */
const translating = computed(() => props.draft.kind === 'translate');
const offerTranslation = computed(() => !!props.translatable && !translating.value);
const wantsTranslation = computed(() => offerTranslation.value && alsoTranslate.value);

watch(
  () => props.draft.id,
  () => {
    const kind = props.draft.kind === 'translate' ? 'translate' : 'write';
    reviews.value = initialReviews(props.draft.fields, props.draft.current_values, {
      kind,
      source: kind === 'translate' ? (props.draft.source_values ?? props.draft.base_values) : null,
      entityType: props.draft.entity_type,
    });
    alsoTranslate.value = true;
    // A new proposal starts from what this one was asked with: nothing
    // typed in the panel is silently dropped by « Régénérer ».
    regenInstructions.value = props.draft.instructions ?? '';
    regenFacts.value = props.draft.human_facts ?? '';
    for (const key of Object.keys(editing)) delete editing[key];
  },
  { immediate: true },
);

/** « Régénérer »: the instructions (and the facts on a writing draft) as
 *  they now stand in the review. */
function regenerate() {
  if (props.withFacts) emit('regenerate', regenInstructions.value, regenFacts.value);
  else emit('regenerate', regenInstructions.value);
}

const accepting = computed(() => canAccept(reviews.value, props.draft.warnings));
const sheetSuspicious = computed(() =>
  props.draft.warnings.some((w) => w.field === '_sheet' && w.code === 'source_suspicious'),
);
/** The brand's website was to be read and brought nothing (draft from the
 *  catalogue alone). */
const webUnavailable = computed(() =>
  props.draft.warnings.some((w) => w.field === '_sheet' && w.code === 'web_unavailable'),
);
const meta = computed(() =>
  t('ai.meta', {
    model: props.draft.model_served ?? '—',
    cost: props.draft.cost_usd ?? '—',
    date: new Date(props.draft.created_at).toLocaleString(intlLocale()),
  }),
);

/** Keep the selection as it stands (the review queue's « a » key). */
function submit(): boolean {
  if (props.busy || !accepting.value) return false;
  emit('accept', acceptPayload(reviews.value), false, wantsTranslation.value);
  return true;
}
defineExpose({ submit });

function warningText(w: AiDraftWarning): string {
  const key = `ai.warning.${w.code}`;
  const text = t(key, { detail: w.detail ?? '' });
  return text === key ? w.code : text;
}

/**
 * The long description is shown as text: the proposal and the current text
 * are untrusted HTML (the server cleans it on save). A parsed document is
 * inert: no script runs, no image loads.
 */
function shown(field: AiDraftField, value: string): string {
  if (!isHtmlField(field, props.draft.entity_type) || !value) return value;
  const blocks = value.replace(/<\/(p|h2|h3|li)>|<br\s*\/?>/gi, '\n');
  const text = new DOMParser().parseFromString(blocks, 'text/html').body.textContent ?? '';
  return text.replace(/\n{3,}/g, '\n\n').trim();
}
</script>

<style scoped>
.ai-compare {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.ai-compare__field {
  border: 1px solid var(--n-line);
  border-radius: var(--n-radius);
  padding: 12px;
}
.ai-compare__field--ignored {
  opacity: 0.55;
}
.ai-compare__head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}
.ai-compare__title {
  margin: 0;
  font-size: 0.95rem;
  font-weight: 600;
  flex: 1 1 auto;
}
.ai-compare__columns {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
@media (max-width: 599px) {
  .ai-compare__columns {
    grid-template-columns: 1fr;
  }
}
.ai-compare__columns--three {
  grid-template-columns: 1fr 1fr 1fr;
}
.ai-compare__col--source {
  opacity: 0.85;
}
@media (max-width: 1023px) {
  .ai-compare__columns--three {
    grid-template-columns: 1fr;
  }
}
.ai-compare__translate {
  margin-right: auto;
}
.ai-compare__caption {
  display: block;
  font-size: 0.75rem;
  text-transform: uppercase;
  opacity: 0.7;
  margin-bottom: 4px;
}
.ai-compare__text {
  margin: 0;
  white-space: pre-wrap;
}
.ai-compare__list,
.ai-compare__warnings {
  margin: 0;
  padding-left: 18px;
}
.ai-compare__warnings {
  list-style: none;
  padding-left: 0;
  margin-top: 8px;
}
.ai-compare__warn--blocking {
  color: var(--n-danger);
}
.ai-compare__warn--soft {
  color: var(--n-warn);
}
.ai-compare__regen,
.ai-compare__actions {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}
.ai-compare__actions {
  justify-content: flex-end;
}
.ai-compare__regen-inputs {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 240px;
}

.ai-compare__source {
  margin-left: 6px;
  font-size: 12px;
}
</style>
