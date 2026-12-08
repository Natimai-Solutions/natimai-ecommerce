<template>
  <!-- A draft (fill): what to tell the model, then « Générer ». -->
  <div v-if="mode === 'fill'" class="ai-panel" :data-testid="`${testid}-panel`">
    <p class="admin-hint q-mb-none">{{ hint ?? $t('ai.propose_hint') }}</p>
    <q-input
      v-model="inputs.instructions"
      :label="$t('ai.instructions')"
      :hint="$t('ai.instructions_help')"
      type="textarea"
      autogrow
      outlined
      dense
      maxlength="1000"
    />
    <q-input
      v-model="inputs.humanFacts"
      type="textarea"
      autogrow
      :label="$t('ai.human_facts')"
      outlined
      dense
      maxlength="2000"
    />
    <slot name="facts-extra" :busy="assist.busy.value" />
    <q-expansion-item
      v-if="showFacts && entityId"
      dense
      dense-toggle
      icon="ph:list-checks"
      :label="$t('ai.assist.facts_sent')"
      :data-testid="`${testid}-facts`"
      @show="refreshPreview"
    >
      <ul v-if="assist.preview.value" class="ai-panel__facts text-caption">
        <li v-for="line in previewLines" :key="line.id">{{ factText(line) }}</li>
        <li v-if="!previewLines.length" class="text-subtle">{{ $t('ai.assist.no_facts') }}</li>
      </ul>
    </q-expansion-item>
    <q-checkbox v-if="assist.insufficient.value" v-model="inputs.force" :label="$t('ai.force')" />
    <p v-if="assist.estimateText.value" class="admin-hint q-mb-none">
      {{ assist.estimateText.value }}
    </p>
    <div class="ai-panel__bar">
      <q-btn
        unelevated
        no-caps
        color="primary"
        :label="$t('ai.generate')"
        :loading="assist.busy.value"
        :disable="!entityId || disabled"
        :data-testid="`${testid}-generate`"
        @click="onGenerate"
      />
      <span v-if="assist.busy.value" class="text-caption text-subtle">{{ $t('ai.generating') }}</span>
    </div>
  </div>

  <!-- Images: an action, the images it reads, then « Analyser ». -->
  <div v-else-if="mode === 'images'" class="ai-panel" :data-testid="`${testid}-images`">
    <p class="admin-hint q-mb-none">{{ hint ?? $t('ai.images.hint') }}</p>
    <AppNotice v-if="!entityId" tone="ok" dense :data-testid="`${testid}-save-first`">
      {{ saveFirst ?? $t('ai.assist.save_first') }}
    </AppNotice>
    <template v-else>
      <q-option-group
        v-model="kind"
        :options="kindOptions"
        type="radio"
        dense
        :disable="assist.busy.value || disabled"
        :data-testid="`${testid}-mode`"
      />
      <p v-if="kindHint(kind)" class="admin-hint q-my-none">{{ kindHint(kind) }}</p>
      <div v-if="previewImages.length" class="ai-panel__images" role="group">
        <button
          v-for="image in previewImages"
          :key="image.id"
          type="button"
          class="ai-panel__image"
          :class="{ 'ai-panel__image--on': selected.includes(image.id) }"
          :aria-pressed="selected.includes(image.id)"
          :disabled="assist.busy.value || disabled"
          :data-testid="`${testid}-image`"
          @click="onToggle(image.id)"
        >
          <img
            v-if="image.thumb_url"
            :src="image.thumb_url"
            :alt="image.alt ?? ''"
            loading="lazy"
          />
          <q-icon v-else name="ph:image" size="32px" />
          <span class="text-caption">{{ roleLabel(image.role) }}</span>
          <span class="text-caption text-subtle">
            {{ image.stored_width }} px · {{ $t('ai.images.tokens', { n: image.tokens }) }}
          </span>
        </button>
      </div>
      <p
        v-else-if="assist.preview.value"
        class="text-subtle q-my-none"
        :data-testid="`${testid}-no-image`"
      >
        {{ $t('ai.images.none') }}
      </p>
      <p v-if="previewImages.length" class="admin-hint q-my-none">
        {{ $t('ai.images.selected', { n: selected.length, max: imageMost }) }}
      </p>
      <p v-if="assist.preview.value?.images_external" class="admin-hint q-my-none">
        {{ $t('ai.images.external', { n: assist.preview.value.images_external }) }}
      </p>
      <q-input
        v-model="inputs.instructions"
        :label="$t('ai.instructions')"
        outlined
        dense
        maxlength="1000"
      />
      <p v-if="imageEstimate" class="admin-hint q-mb-none">{{ imageEstimate }}</p>
      <div class="ai-panel__bar">
        <q-btn
          unelevated
          no-caps
          color="primary"
          icon="ph:eye"
          :label="generateLabel ?? $t('ai.images.analyse')"
          :loading="assist.busy.value"
          :disable="disabled || !kind || (!!assist.preview.value && !selected.length)"
          :data-testid="`${testid}-generate`"
          @click="onImages"
        />
        <span v-if="assist.busy.value" class="text-caption text-subtle">{{ $t('ai.generating') }}</span>
      </div>
      <AppNotice v-if="assist.error.value" tone="error" dense :data-testid="`${testid}-error`">
        {{ assist.error.value }}
      </AppNotice>
      <AiAdviceCards
        v-if="assist.advice.value"
        :advice="assist.advice.value"
        :entity-type="assist.entityType"
        :fields="[]"
        :field-label="fieldLabel ?? ((field: string) => field)"
        :image-label="imageLabel"
        :disabled="disabled"
        :testid="testid"
      />
    </template>
  </div>

  <!-- An advice: a kind, what the form holds, then suggestions to take. -->
  <q-card v-else flat bordered :data-testid="testid">
    <q-card-section class="q-gutter-y-sm">
      <h3 class="ai-panel__heading row items-center no-wrap q-gutter-x-xs">
        <q-icon name="ph:sparkle" />
        <span>{{ title ?? $t('ai.assist.title') }}</span>
      </h3>
      <p v-if="hint" class="admin-hint q-my-none">{{ hint }}</p>

      <AppNotice v-if="!entityId" tone="ok" dense :data-testid="`${testid}-save-first`">
        {{ saveFirst ?? $t('ai.assist.save_first') }}
      </AppNotice>
      <template v-else>
        <q-option-group
          v-model="kind"
          :options="kindOptions"
          type="radio"
          dense
          :disable="assist.busy.value || disabled"
          :data-testid="`${testid}-mode`"
        />
        <p v-if="kindHint(kind)" class="admin-hint q-my-none">{{ kindHint(kind) }}</p>
        <slot name="facts-extra" :kind="kind" :busy="assist.busy.value" />
        <div class="row items-center q-gutter-sm">
          <q-btn
            color="primary"
            unelevated
            no-caps
            icon="ph:sparkle"
            :label="generateLabel ?? $t('ai.generate')"
            :loading="assist.busy.value"
            :disable="disabled || !askable"
            :data-testid="`${testid}-generate`"
            @click="onAdvise"
          />
          <span v-if="assist.busy.value" class="text-caption text-subtle">
            {{ $t('ai.generating') }}
          </span>
        </div>
        <AppNotice v-if="assist.error.value" tone="error" dense :data-testid="`${testid}-error`">
          {{ assist.error.value }}
        </AppNotice>
        <AiAdviceCards
          v-if="assist.advice.value"
          :advice="assist.advice.value"
          :entity-type="assist.entityType"
          :fields="fields ?? []"
          :field-label="fieldLabel ?? ((field: string) => field)"
          :disabled="disabled"
          :suggest="suggest"
          :testid="testid"
          @apply="emit('apply', $event)"
        />
      </template>
    </q-card-section>
  </q-card>
</template>

<script setup lang="ts">
/**
 * The AI help panel of any form (lot 6).
 *
 * `fill`: the instructions, the facts a person adds, « propose anyway » on
 * thin data, the estimate, then « Générer »: the draft is reviewed in
 * `AiDraftCompare` by the form (`drafted`). `advise`: the kinds of advice
 * the type offers, what the form holds (the `facts-extra` slot: a brief,
 * an audience…), then the answer in `AiAdviceCards`, taken into the form
 * only (`apply`, `suggest`). `images` (lot 6, step 3): an action (the
 * alternative text, or an advice on images), the entity's library images
 * it reads (their tokens; the server's choice first), then the draft
 * (`drafted`, an alternative text) or the advice cards. The state is the
 * form's `useAiAssist`: the panel may close and open again without losing
 * it.
 */
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppNotice from '@app/ui/AppNotice.vue';

import type { AiDraft } from '@/api/ai';
import AiAdviceCards from '@/components/ai/AiAdviceCards.vue';
import type { AiAssist } from '@/composables/useAiAssist';
import {
  IMAGE_ALT_ACTION,
  factText,
  imageLimit,
  toggleImage,
  type AdviseOptions,
} from '@/utils/aiAssist';

const props = withDefaults(
  defineProps<{
    assist: AiAssist;
    entityId: string | null | undefined;
    mode?: 'fill' | 'advise' | 'images';
    disabled?: boolean;
    /** Prefix of the `data-testid`s. */
    testid?: string;
    title?: string;
    hint?: string;
    saveFirst?: string;
    generateLabel?: string;
    // -- fill --
    /** Show the estimate when the panel opens. */
    showEstimate?: boolean;
    /** Offer « what will be sent » (the preview of the facts). */
    showFacts?: boolean;
    /** Ask for these fields only (a field's own button); all when absent. */
    fillFields?: readonly string[] | null;
    // -- advise --
    kinds?: readonly string[];
    /** i18n prefixes of a kind's label and hint (`<prefix>.<kind>`). */
    kindLabelKey?: string;
    kindHintKey?: string;
    /** Whether the kind can be asked with what the form holds. */
    canAsk?: (kind: string) => boolean;
    /** What the form sends with the kind (texts, brief, context). */
    adviseOptions?: (kind: string) => Omit<AdviseOptions, 'kind'>;
    /** The text when the answer takes longer than the poll waits. */
    tooLongKey?: string;
    fields?: readonly string[];
    fieldLabel?: (field: string) => string;
    suggest?: ((field: string, original: string, replacement: string) => boolean) | undefined;
    // -- images --
    /** The alternative text is asked as a draft (else as an advice). */
    altDraft?: boolean;
    /** The image an alternative text is written from by default (a
     * section's image; the media library image itself needs none). */
    altImageIds?: readonly string[] | null;
  }>(),
  {
    mode: 'fill',
    disabled: false,
    testid: 'ai-assist',
    showEstimate: true,
    showFacts: false,
    kinds: () => [],
    kindLabelKey: 'ai.assist.kind',
    kindHintKey: 'ai.assist.kind_hint',
    tooLongKey: 'common.network_error',
    altDraft: false,
  },
);
const emit = defineEmits<{
  /** A draft was written: the form opens its review. */
  drafted: [draft: AiDraft];
  /** Put proposed texts into the form. */
  apply: [payload: { lang: string; fields: Record<string, string> }];
}>();

const i18n = useI18n();
const t = i18n.t;
const te = (key: string) => i18n.te(key);
/** The fill's inputs, kept by the form's `useAiAssist`. */
const inputs = props.assist.inputs;
const kind = ref<string>(props.kinds[0] ?? '');

const kindOptions = computed(() =>
  props.kinds.map((value) => ({ value, label: label(`${props.kindLabelKey}.${value}`, value) })),
);
const askable = computed(() => !!kind.value && (props.canAsk?.(kind.value) ?? true));
const previewLines = computed(() => [
  ...(props.assist.preview.value?.facts ?? []),
  ...(props.assist.preview.value?.human_facts ?? []),
]);

/** The images the action reads (ids), the server's choice until changed. */
const selected = ref<string[]>([]);
const imageMost = computed(() => imageLimit(kind.value));
const previewImages = computed(() => props.assist.preview.value?.images ?? []);
const imageEstimate = computed(() => {
  const p = props.assist.preview.value;
  if (props.mode !== 'images' || !p?.estimated_usd) return '';
  return t('ai.images.estimate', {
    cost: Number(p.estimated_usd).toFixed(2),
    tokens: p.image_tokens,
  });
});
/** Bumped by each preview: an older answer is dropped. */
let previewRun = 0;

function roleLabel(role: string): string {
  return label(`ai.images.role.${role}`, role);
}

/** « Image 2 (galerie) »: how a suggestion names its image. */
function imageLabel(id: string): string {
  const index = previewImages.value.findIndex((image) => image.id === id);
  if (index < 0) return '';
  const image = previewImages.value[index];
  return t('ai.images.image_n', { n: index + 1, role: roleLabel(image?.role ?? '') });
}

function imageOptions(ids: readonly string[] | null): Omit<AdviseOptions, 'kind'> {
  return { instructions: props.assist.inputs.instructions, imageIds: ids };
}

async function refreshImages(ids: readonly string[] | null) {
  if (props.mode !== 'images' || !props.entityId || !kind.value) return;
  const mine = ++previewRun;
  const answer =
    kind.value === IMAGE_ALT_ACTION && props.altDraft
      ? await props.assist.loadPreview(props.entityId, { imageIds: ids ?? props.altImageIds })
      : await props.assist.loadAdvicePreview(props.entityId, {
          ...imageOptions(ids),
          kind: kind.value,
        });
  if (mine !== previewRun || !answer) return;
  selected.value = answer.images.filter((image) => image.selected).map((image) => image.id);
}

function onToggle(id: string) {
  selected.value = toggleImage(selected.value, id, imageMost.value);
  if (selected.value.length) void refreshImages(selected.value);
}

async function onImages() {
  if (!props.entityId || props.assist.busy.value || !kind.value) return;
  const ids = selected.value.length ? selected.value : null;
  if (kind.value === IMAGE_ALT_ACTION && props.altDraft) {
    const draft = await props.assist.generate(props.entityId, {
      instructions: props.assist.inputs.instructions,
      imageIds: ids ?? props.altImageIds,
    });
    if (draft) emit('drafted', draft);
    return;
  }
  await props.assist.advise(
    props.entityId,
    { ...imageOptions(ids), kind: kind.value },
    props.tooLongKey,
  );
}

watch(kind, () => {
  selected.value = [];
  void refreshImages(null);
});

function label(key: string, fallback: string): string {
  return te(key) ? t(key) : fallback;
}

function kindHint(value: string): string {
  const key = `${props.kindHintKey}.${value}`;
  return te(key) ? t(key) : '';
}

watch(
  () => props.kinds,
  (list) => {
    if (!list.includes(kind.value)) kind.value = list[0] ?? '';
  },
);

onMounted(() => {
  if (props.mode === 'fill' && props.showEstimate) void props.assist.loadEstimate();
  if (props.mode === 'images') void refreshImages(null);
});

function refreshPreview() {
  if (!props.entityId) return;
  void props.assist.loadPreview(props.entityId, {
    instructions: props.assist.inputs.instructions,
    humanFacts: props.assist.inputs.humanFacts,
    force: props.assist.inputs.force,
    fields: props.fillFields ?? null,
  });
}

async function onGenerate() {
  if (!props.entityId) return;
  const draft = await props.assist.generate(props.entityId, {
    instructions: props.assist.inputs.instructions,
    humanFacts: props.assist.inputs.humanFacts,
    force: props.assist.inputs.force,
    fields: props.fillFields ?? null,
  });
  if (draft) emit('drafted', draft);
}

async function onAdvise() {
  if (!props.entityId || props.assist.busy.value || !askable.value) return;
  await props.assist.advise(
    props.entityId,
    { ...(props.adviseOptions?.(kind.value) ?? {}), kind: kind.value },
    props.tooLongKey,
  );
}
</script>

<style scoped>
.ai-panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  border-radius: 8px;
  background: var(--n-tile);
}
.ai-panel__bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.ai-panel__heading {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}
.ai-panel__images {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
  gap: 8px;
}
.ai-panel__image {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding: 6px;
  border: 2px solid var(--n-line);
  border-radius: var(--n-radius);
  background: var(--n-surface, transparent);
  color: inherit;
  cursor: pointer;
  text-align: center;
}
.ai-panel__image--on {
  border-color: var(--q-primary);
}
.ai-panel__image img {
  width: 100%;
  height: 90px;
  object-fit: contain;
}
.ai-panel__facts {
  margin: 0;
  padding-left: 18px;
}
</style>
