<template>
  <!-- A draft (fill): what to tell the model, then « Générer ». -->
  <div v-if="mode === 'fill'" class="ai-panel" :data-testid="`${testid}-panel`">
    <p class="admin-hint q-mb-none">{{ hint ?? $t('ai.propose_hint') }}</p>
    <q-input
      v-model="inputs.instructions"
      :label="$t('ai.instructions')"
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
      <span v-if="assist.busy.value" class="admin-hint">{{ $t('ai.generating') }}</span>
    </div>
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
 * only (`apply`, `suggest`). The state is the form's `useAiAssist`: the
 * panel may close and open again without losing it.
 */
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppNotice from '@app/ui/AppNotice.vue';

import type { AiDraft } from '@/api/ai';
import AiAdviceCards from '@/components/ai/AiAdviceCards.vue';
import type { AiAssist } from '@/composables/useAiAssist';
import { factText, type AdviseOptions } from '@/utils/aiAssist';

const props = withDefaults(
  defineProps<{
    assist: AiAssist;
    entityId: string | null | undefined;
    mode?: 'fill' | 'advise';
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
.ai-panel__facts {
  margin: 0;
  padding-left: 18px;
}
</style>
