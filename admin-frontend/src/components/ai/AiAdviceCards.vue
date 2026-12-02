<template>
  <div class="ai-advice" :data-testid="`${testid}-result`">
    <AppNotice v-if="suspicious" tone="warning" dense>
      {{ $t('ai.warning.source_suspicious') }}
    </AppNotice>
    <div
      v-if="aboutImages.length"
      class="ai-advice__chips"
      :data-testid="`${testid}-image-warnings`"
    >
      <StatusTag
        v-for="(w, i) in aboutImages"
        :key="i"
        :tone="warningTone(w)"
        icon="ph:image"
        :label="imageWarningText(w)"
      />
    </div>
    <template v-if="proposed.length">
      <div class="row items-center">
        <span class="text-weight-medium col">
          {{ $t('blog_ai.proposal', { lang: advice.lang.toUpperCase() }) }}
        </span>
        <q-btn
          flat
          dense
          no-caps
          color="primary"
          :label="$t('blog_ai.use_all')"
          :disable="disabled"
          :data-testid="`${testid}-use-all`"
          @click="useFields(proposed)"
        />
      </div>
      <div v-for="field in proposed" :key="field" class="ai-advice__item">
        <div class="row items-center no-wrap q-gutter-x-sm">
          <span class="text-caption text-weight-medium col">{{ fieldLabel(field) }}</span>
          <StatusTag v-if="used.has(field)" tone="ok" icon="ph:check" :label="$t('blog_ai.used')" />
          <q-btn
            flat
            dense
            no-caps
            color="primary"
            :label="$t('blog_ai.use')"
            :disable="disabled"
            @click="useFields([field])"
          />
        </div>
        <div class="ai-advice__text">{{ shown(field, advice.fields[field] ?? '') }}</div>
        <div v-if="warningsFor(warnings, field).length" class="ai-advice__chips">
          <StatusTag
            v-for="(w, i) in warningsFor(warnings, field)"
            :key="i"
            :tone="warningTone(w)"
            :icon="w.blocking ? 'ph:warning-octagon' : 'ph:warning'"
            :label="warningText(w)"
          />
        </div>
      </div>
    </template>

    <template v-if="corrections">
      <p v-if="!advice.suggestions.length" class="text-subtle q-my-none">
        {{ $t('blog_ai.no_suggestion') }}
      </p>
      <div
        v-for="(s, index) in advice.suggestions"
        :key="index"
        class="ai-advice__item"
        :data-testid="`${testid}-suggestion`"
      >
        <div class="row items-center no-wrap q-gutter-x-sm">
          <span class="text-caption text-weight-medium col">
            {{ suggestionHeading(s) }}
          </span>
          <StatusTag
            v-if="s.severity === 'warning'"
            tone="warn"
            icon="ph:warning"
            :label="$t('ai.images.to_fix')"
          />
          <q-btn
            v-if="copyable(s)"
            flat
            dense
            no-caps
            color="primary"
            icon="ph:copy"
            :label="$t('ai.images.copy')"
            :disable="disabled || warningsFor(warnings, index).some((w) => w.blocking)"
            :data-testid="`${testid}-copy`"
            @click="copy(s.text)"
          />
          <StatusTag
            v-if="applied.has(index)"
            tone="ok"
            icon="ph:check"
            :label="$t('blog_ai.applied')"
          />
          <q-btn
            v-else-if="suggest && s.original"
            flat
            dense
            no-caps
            color="primary"
            :label="$t('blog_ai.apply')"
            :disable="disabled || !s.found || missing.has(index)"
            @click="useSuggestion(index)"
          />
        </div>
        <div class="ai-advice__text">
          <template v-if="s.original">
            <del>{{ shown(s.field ?? '', s.original) }}</del>
            <span aria-hidden="true"> → </span>
          </template>
          <ins>{{ shown(s.field ?? '', s.text) }}</ins>
        </div>
        <p v-if="s.where" class="text-caption text-subtle q-my-none">
          {{ $t('ai.images.where', { where: s.where }) }}
        </p>
        <p v-if="!s.found || missing.has(index)" class="text-caption text-subtle q-my-none">
          {{ $t('blog_ai.not_found') }}
        </p>
        <div v-if="warningsFor(warnings, index).length" class="ai-advice__chips">
          <StatusTag
            v-for="(w, i) in warningsFor(warnings, index)"
            :key="i"
            :tone="warningTone(w)"
            :icon="w.blocking ? 'ph:warning-octagon' : 'ph:warning'"
            :label="warningText(w)"
          />
        </div>
      </div>
    </template>

    <div v-if="advice.missing_facts.length" class="text-caption">
      <strong>{{ $t('ai.missing_facts') }} :</strong>
      {{ advice.missing_facts.join(', ') }}
    </div>
    <ul v-if="advice.notes.length" class="ai-advice__notes text-caption">
      <li v-for="(note, i) in advice.notes" :key="i">{{ note }}</li>
    </ul>
    <p class="admin-hint q-my-none">{{ $t('blog_ai.review_hint') }}</p>
  </div>
</template>

<script setup lang="ts">
/**
 * The answer of an advice (lot 6; the result cards of the blog assist of
 * lot 5, for any type): proposed texts taken into the form one by one or
 * all at once (`apply`), corrections applied to the form (`suggest`),
 * the checker's warnings. Nothing is saved from here: the person reviews,
 * saves and submits as usual.
 */
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { copyToClipboard, useQuasar } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';

import type { AiAdvice } from '@/api/ai';
import { isHtmlField, type AiDraftField } from '@/utils/aiDraft';
import {
  imageWarnings,
  proposedIn,
  warningTone,
  warningsFor,
  type AdviceWarning,
} from '@/utils/aiAssist';

const props = withDefaults(
  defineProps<{
    advice: AiAdvice;
    entityType: string;
    /** The type's fields, in form order (others are not shown). */
    fields: readonly string[];
    fieldLabel: (field: string) => string;
    disabled?: boolean;
    /** Apply a correction to the form; false when the passage is gone. */
    suggest?: ((field: string, original: string, replacement: string) => boolean) | undefined;
    /** The advice kinds whose suggestions are corrections to apply. */
    correctionKinds?: readonly string[];
    /** How a suggestion names its image (an advice on images). */
    imageLabel?: ((id: string) => string) | undefined;
    testid?: string;
  }>(),
  {
    disabled: false,
    correctionKinds: () => ['proofread'],
    testid: 'ai-advice',
  },
);
const emit = defineEmits<{
  /** Put proposed texts into the form (`lang`: the shop's or the target). */
  apply: [payload: { lang: string; fields: Record<string, string> }];
}>();

const { t } = useI18n();
const $q = useQuasar();
const used = ref(new Set<string>());
const applied = ref(new Set<number>());
const missing = ref(new Set<number>());

const warnings = computed<AdviceWarning[]>(() => props.advice.warnings ?? []);
const proposed = computed(() => proposedIn(props.fields, props.advice.fields));
const corrections = computed(
  () => props.correctionKinds.includes(props.advice.kind) || !!props.advice.suggestions.length,
);
const suspicious = computed(() =>
  warnings.value.some((w) => w.field === '_sheet' && w.code === 'source_suspicious'),
);

// Another answer: nothing used yet.
watch(
  () => props.advice,
  () => {
    used.value = new Set();
    applied.value = new Set();
    missing.value = new Set();
  },
);

/** The fields of an alternative text proposed as an advice (copied by
 * hand: an image is edited in the media library). */
const ALT_FIELDS = new Set(['alt', 'alt_en']);

const aboutImages = computed(() => imageWarnings(warnings.value));

type Suggestion = AiAdvice['suggestions'][number];

function suggestionHeading(s: Suggestion): string {
  const parts: string[] = [];
  if (s.image_id && props.imageLabel) parts.push(props.imageLabel(s.image_id));
  if (s.field)
    parts.push(
      ALT_FIELDS.has(s.field) ? t(`ai.images.field.${s.field}`) : props.fieldLabel(s.field),
    );
  if (s.reason) parts.push(s.reason);
  return parts.filter(Boolean).join(' · ');
}

function copyable(s: Suggestion): boolean {
  return !!s.field && ALT_FIELDS.has(s.field) && !s.original;
}

async function copy(text: string) {
  try {
    await copyToClipboard(text);
    $q.notify({ type: 'positive', message: t('ai.images.copied') });
  } catch {
    $q.notify({ type: 'warning', message: t('ai.images.copy_failed') });
  }
}

function imageWarningText(w: AdviceWarning): string {
  const text = warningText(w);
  const id = w.field.startsWith('image:') ? w.field.slice('image:'.length) : '';
  const name = id && props.imageLabel ? props.imageLabel(id) : '';
  return name ? `${name} · ${text}` : text;
}

function warningText(w: AdviceWarning): string {
  const key = `ai.warning.${w.code}`;
  const text = t(key, { detail: w.detail ?? '' });
  return text === key ? w.code : text;
}

/** HTML is shown as text: the proposal is untrusted (a parsed document is
 * inert: no script runs, no image loads). */
function shown(field: string, value: string): string {
  if (!value || !isHtmlField(field as AiDraftField, props.entityType)) return value;
  const blocks = value.replace(/<\/(p|h2|h3|li)>|<br\s*\/?>/gi, '\n');
  const text = new DOMParser().parseFromString(blocks, 'text/html').body.textContent ?? '';
  return text.replace(/\n{3,}/g, '\n\n').trim();
}

function useFields(list: readonly string[]) {
  const picked: Record<string, string> = {};
  for (const field of list) {
    const value = props.advice.fields[field];
    if (value) picked[field] = value;
  }
  if (!Object.keys(picked).length) return;
  emit('apply', { lang: props.advice.lang, fields: picked });
  used.value = new Set([...used.value, ...Object.keys(picked)]);
}

function useSuggestion(index: number) {
  const s = props.advice.suggestions[index];
  if (!s || !s.field || !s.original || !props.suggest) return;
  if (props.suggest(s.field, s.original, s.text)) {
    applied.value = new Set([...applied.value, index]);
  } else {
    missing.value = new Set([...missing.value, index]);
  }
}
</script>

<style scoped>
.ai-advice {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.ai-advice__item {
  border: 1px solid var(--n-line);
  border-radius: var(--n-radius);
  padding: 8px;
}
.ai-advice__text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 0.875rem;
  margin-top: 4px;
}
.ai-advice__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 6px;
}
.ai-advice__notes {
  margin: 0;
  padding-left: 18px;
}
</style>
