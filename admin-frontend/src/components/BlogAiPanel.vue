<template>
  <q-card flat bordered data-testid="blog-ai">
    <q-card-section class="q-gutter-y-sm">
      <h3 class="blog-ai__heading row items-center no-wrap q-gutter-x-xs">
        <q-icon name="ph:sparkle" />
        <span>{{ $t('blog_ai.title') }}</span>
      </h3>
      <p class="admin-hint q-my-none">{{ $t('blog_ai.hint') }}</p>

      <AppNotice v-if="!postId" tone="ok" dense data-testid="blog-ai-save-first">
        {{ $t('blog_ai.save_first') }}
      </AppNotice>
      <template v-else>
        <q-option-group
          v-model="mode"
          :options="modeOptions"
          type="radio"
          dense
          :disable="busy || disabled"
          data-testid="blog-ai-mode"
        />
        <p class="admin-hint q-my-none">{{ $t(`blog_ai.mode_hint.${mode}`) }}</p>
        <template v-if="mode === 'outline'">
          <q-input
            v-model="brief"
            type="textarea"
            autogrow
            outlined
            dense
            counter
            :maxlength="BLOG_BRIEF_MAX"
            :label="$t('blog_ai.brief')"
            :hint="$t('blog_ai.brief_hint')"
            :disable="busy || disabled"
            data-testid="blog-ai-brief"
          />
          <q-input
            v-model="audience"
            outlined
            dense
            maxlength="200"
            :label="$t('blog_ai.audience')"
            :disable="busy || disabled"
          />
        </template>
        <div class="row items-center q-gutter-sm">
          <q-btn
            color="primary"
            unelevated
            no-caps
            icon="ph:sparkle"
            :label="$t('blog_ai.generate')"
            :loading="busy"
            :disable="disabled || !askable"
            data-testid="blog-ai-generate"
            @click="generate"
          />
          <span v-if="busy" class="text-caption text-subtle">{{ $t('ai.generating') }}</span>
        </div>
        <AppNotice v-if="error" tone="error" dense data-testid="blog-ai-error">{{
          error
        }}</AppNotice>

        <div v-if="result" class="blog-ai__result" data-testid="blog-ai-result">
          <AppNotice v-if="suspicious" tone="warning" dense>
            {{ $t('ai.warning.source_suspicious') }}
          </AppNotice>
          <template v-if="fields.length">
            <div class="row items-center">
              <span class="text-weight-medium col">
                {{ $t('blog_ai.proposal', { lang: result.lang.toUpperCase() }) }}
              </span>
              <q-btn
                flat
                dense
                no-caps
                color="primary"
                :label="$t('blog_ai.use_all')"
                :disable="disabled"
                data-testid="blog-ai-use-all"
                @click="useFields(fields)"
              />
            </div>
            <div v-for="field in fields" :key="field" class="blog-ai__item">
              <div class="row items-center no-wrap q-gutter-x-sm">
                <span class="text-caption text-weight-medium col">{{ fieldLabel(field) }}</span>
                <StatusTag
                  v-if="used.has(field)"
                  tone="ok"
                  icon="ph:check"
                  :label="$t('blog_ai.used')"
                />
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
              <div class="blog-ai__text">{{ shown(field, result.fields[field] ?? '') }}</div>
              <div v-if="warningsFor(warnings, field).length" class="blog-ai__chips">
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

          <template v-if="result.mode === 'proofread'">
            <p v-if="!result.suggestions.length" class="text-subtle q-my-none">
              {{ $t('blog_ai.no_suggestion') }}
            </p>
            <div
              v-for="(s, index) in result.suggestions"
              :key="index"
              class="blog-ai__item"
              data-testid="blog-ai-suggestion"
            >
              <div class="row items-center no-wrap q-gutter-x-sm">
                <span class="text-caption text-weight-medium col">
                  {{ fieldLabel(s.field) }} · {{ s.reason }}
                </span>
                <StatusTag
                  v-if="applied.has(index)"
                  tone="ok"
                  icon="ph:check"
                  :label="$t('blog_ai.applied')"
                />
                <q-btn
                  v-else
                  flat
                  dense
                  no-caps
                  color="primary"
                  :label="$t('blog_ai.apply')"
                  :disable="disabled || !s.found || missing.has(index)"
                  @click="useSuggestion(index)"
                />
              </div>
              <div class="blog-ai__text">
                <del>{{ shown(s.field, s.original) }}</del>
                <span aria-hidden="true"> → </span>
                <ins>{{ shown(s.field, s.replacement) }}</ins>
              </div>
              <p v-if="!s.found || missing.has(index)" class="text-caption text-subtle q-my-none">
                {{ $t('blog_ai.not_found') }}
              </p>
              <div v-if="warningsFor(warnings, index).length" class="blog-ai__chips">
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

          <div v-if="result.missing_facts.length" class="text-caption">
            <strong>{{ $t('ai.missing_facts') }} :</strong>
            {{ result.missing_facts.join(', ') }}
          </div>
          <ul v-if="result.notes.length" class="blog-ai__notes text-caption">
            <li v-for="(note, i) in result.notes" :key="i">{{ note }}</li>
          </ul>
          <p class="admin-hint q-my-none">{{ $t('blog_ai.review_hint') }}</p>
        </div>
      </template>
    </q-card-section>
  </q-card>
</template>

<script setup lang="ts">
/**
 * « Aide IA » of the article form (AI writing, lot 5): an outline from a
 * brief, the standfirst and SEO texts from the body, a proofreading, the
 * English version. The answer only fills the form (`apply`, `suggest`):
 * the writer reviews, saves and submits as usual. No amount is shown here
 * (the editorial roles never see one). Error texts come from the shared
 * catalogue, never from the server.
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import { apiErrorText } from '@app/utils';

import {
  AI_OPEN_STATUSES,
  getAiGeneration,
  requestBlogAssist,
  type AiGeneration,
  type BlogAssistResult,
} from '@/api/ai';
import { extractApiError } from '@/api/errors';
import { currentLocale } from '@/i18n/global';
import {
  BLOG_AI_MODES,
  BLOG_BRIEF_MAX,
  canAsk,
  isBlogAiField,
  proposedFields,
  warningTone,
  warningsFor,
  type BlogAiField,
  type BlogAiMode,
  type BlogAiWarning,
} from '@/utils/blogAi';

const props = defineProps<{
  /** The saved article (the assist needs one: it reads its cited products). */
  postId: string | null;
  /** The texts in the shop's language, as the form holds them. */
  texts: Record<BlogAiField, string>;
  kind: string;
  disabled?: boolean;
  /** Apply a proofreading suggestion to the form; false when the passage
   * is no longer there. */
  suggest: (field: BlogAiField, original: string, replacement: string) => boolean;
}>();
const emit = defineEmits<{
  /** Put proposed texts into the form (`lang`: the shop's or the target). */
  apply: [payload: { lang: string; fields: Partial<Record<BlogAiField, string>> }];
}>();

const { t } = useI18n();
const POLL_MS = 2000;
const POLL_MAX = 150; // 5 minutes

const mode = ref<BlogAiMode>('outline');
const brief = ref('');
const audience = ref('');
const busy = ref(false);
const error = ref<string | null>(null);
const result = ref<BlogAssistResult | null>(null);
const used = ref(new Set<string>());
const applied = ref(new Set<number>());
const missing = ref(new Set<number>());
/** Bumped on each request and on unmount: a running poll stops. */
let run = 0;

const modeOptions = computed(() =>
  BLOG_AI_MODES.map((value) => ({ value, label: t(`blog_ai.mode.${value}`) })),
);
const askable = computed(() => canAsk(mode.value, props.texts, brief.value));
const warnings = computed<BlogAiWarning[]>(() => result.value?.warnings ?? []);
const fields = computed(() => proposedFields(result.value?.fields));
const suspicious = computed(() =>
  warnings.value.some((w) => w.field === '_sheet' && w.code === 'source_suspicious'),
);

// Another article: start afresh.
watch(
  () => props.postId,
  () => {
    run += 1;
    busy.value = false;
    error.value = null;
    result.value = null;
    brief.value = '';
    audience.value = '';
  },
);

function fieldLabel(field: string): string {
  const keys: Record<BlogAiField, string> = {
    title: 'blog.title_field',
    excerpt: 'blog.excerpt_field',
    body_html: 'blog.body',
    seo_title: 'blog.seo_title',
    seo_description: 'blog.seo_description',
  };
  return isBlogAiField(field) ? t(keys[field]) : field;
}

function warningText(w: BlogAiWarning): string {
  const key = `ai.warning.${w.code}`;
  const text = t(key, { detail: w.detail ?? '' });
  return text === key ? w.code : text;
}

/** HTML is shown as text: the proposal is untrusted (a parsed document is
 * inert: no script runs, no image loads). */
function shown(field: string, value: string): string {
  if (field !== 'body_html' || !value) return value;
  const blocks = value.replace(/<\/(p|h2|h3|li)>|<br\s*\/?>/gi, '\n');
  const text = new DOMParser().parseFromString(blocks, 'text/html').body.textContent ?? '';
  return text.replace(/\n{3,}/g, '\n\n').trim();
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

async function generate() {
  if (!props.postId || busy.value || !askable.value) return;
  run += 1;
  const mine = run;
  busy.value = true;
  error.value = null;
  result.value = null;
  used.value = new Set();
  applied.value = new Set();
  missing.value = new Set();
  try {
    const started = await requestBlogAssist(props.postId, {
      mode: mode.value,
      brief: mode.value === 'outline' ? brief.value.trim() || null : null,
      audience: mode.value === 'outline' ? audience.value.trim() || null : null,
      kind: props.kind,
      texts: { ...props.texts },
    });
    const generation = await poll(started, mine);
    if (!generation || mine !== run) return;
    if (generation.status === 'succeeded' && generation.assist) {
      result.value = generation.assist;
      return;
    }
    error.value =
      apiErrorText(generation.error_code ?? null, null, currentLocale()) ??
      t(AI_OPEN_STATUSES.has(generation.status) ? 'blog_ai.too_long' : 'common.network_error');
  } catch (err) {
    if (mine === run) error.value = extractApiError(err) ?? t('common.network_error');
  } finally {
    if (mine === run) busy.value = false;
  }
}

function useFields(list: readonly BlogAiField[]) {
  const answer = result.value;
  if (!answer) return;
  const picked: Partial<Record<BlogAiField, string>> = {};
  for (const field of list) {
    const value = answer.fields[field];
    if (value) picked[field] = value;
  }
  if (!Object.keys(picked).length) return;
  emit('apply', { lang: answer.lang, fields: picked });
  used.value = new Set([...used.value, ...Object.keys(picked)]);
}

function useSuggestion(index: number) {
  const s = result.value?.suggestions[index];
  if (!s || !isBlogAiField(s.field)) return;
  if (props.suggest(s.field, s.original, s.replacement)) {
    applied.value = new Set([...applied.value, index]);
  } else {
    missing.value = new Set([...missing.value, index]);
  }
}

onBeforeUnmount(() => {
  run += 1;
});
</script>

<style scoped>
.blog-ai__heading {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}
.blog-ai__result {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.blog-ai__item {
  border: 1px solid var(--n-line);
  border-radius: var(--n-radius);
  padding: 8px;
}
.blog-ai__text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 0.875rem;
  margin-top: 4px;
}
.blog-ai__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 6px;
}
.blog-ai__notes {
  margin: 0;
  padding-left: 18px;
}
</style>
