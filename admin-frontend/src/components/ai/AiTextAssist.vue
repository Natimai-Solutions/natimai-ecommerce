<template>
  <AiAssistButton
    v-if="!translateOnly"
    v-bind="$attrs"
    :entity-type="entityType"
    :entity-id="entityId"
    :mode="buttonMode"
    :compact="compact"
    :label="label"
    :busy="busy"
    :data-testid="`${testid}-open`"
    @click="openDialog"
  />
  <q-btn
    v-else-if="translateButtonShown"
    v-bind="$attrs"
    outline
    no-caps
    color="primary"
    icon="ph:translate"
    :label="label ?? $t('ai.translation.propose')"
    :disable="busy || !entityId"
    :data-testid="`${testid}-open`"
    @click="openDialog"
  >
    <q-tooltip v-if="!entityId">{{ $t('ai.assist.save_first') }}</q-tooltip>
  </q-btn>

  <q-dialog v-model="open" @hide="onHide">
    <q-card class="ai-text-assist" :data-testid="`${testid}-dialog`">
      <q-card-section class="row items-center no-wrap">
        <div class="text-h6 col">{{ heading }}</div>
        <q-btn v-close-popup flat round dense icon="ph:x" :aria-label="$t('ai.close')" />
      </q-card-section>

      <!-- Unsaved edits: a draft would replace them in the form. -->
      <q-card-section v-if="unsaved && !adviceShown">
        <AppNotice tone="warning" dense :data-testid="`${testid}-unsaved`">{{
          $t('ai.assist.save_changes_first')
        }}</AppNotice>
      </q-card-section>

      <!-- A translation to review. -->
      <q-card-section v-else-if="translationAi.draft.value && !unsaved">
        <AppNotice v-if="translationAi.error.value" tone="error" dense class="q-mb-sm">
          {{ translationAi.error.value }}
        </AppNotice>
        <AiDraftCompare
          :draft="translationAi.draft.value"
          :busy="translationAi.busy.value || translationAi.accepting.value"
          :field-label="fieldLabel"
          @accept="onTranslationAccept"
          @reject="onTranslationReject"
          @regenerate="onTranslate"
        />
      </q-card-section>

      <!-- A draft to review. -->
      <q-card-section v-else-if="assist.draft.value && !unsaved">
        <AppNotice v-if="assist.error.value" tone="error" dense class="q-mb-sm">
          {{ assist.error.value }}
        </AppNotice>
        <AiDraftCompare
          :draft="assist.draft.value"
          :busy="assist.busy.value || assist.accepting.value"
          :can-force="assist.canForce.value"
          :field-label="fieldLabel"
          :translatable="translatableAfter"
          with-facts
          @accept="onAccept"
          @reject="onReject"
          @regenerate="onRegenerate"
        />
      </q-card-section>

      <q-card-section v-else class="q-gutter-y-md">
        <AppNotice
          v-if="unsaved && (fillShown || translateShown)"
          tone="warning"
          dense
          :data-testid="`${testid}-unsaved`"
          >{{ $t('ai.assist.save_changes_first') }}</AppNotice
        >
        <AppNotice
          v-else-if="fillShown && otherDraft"
          tone="warning"
          dense
          :data-testid="`${testid}-other-draft`"
          >{{ $t('ai.assist.other_draft_pending') }}</AppNotice
        >
        <template v-else-if="fillShown">
          <AiAssistPanel
            :assist="assist"
            :entity-id="entityId"
            :fill-fields="fields ?? null"
            :testid="`${testid}-fill`"
            show-facts
          />
          <AppNotice v-if="assist.error.value" tone="error" dense>{{
            assist.error.value
          }}</AppNotice>
        </template>
        <AppNotice v-else-if="fillRefusedKey" tone="ok" dense>{{ $t(fillRefusedKey) }}</AppNotice>
        <AiAssistPanel
          v-if="adviceShown"
          :assist="adviceAi"
          :entity-id="entityId"
          mode="advise"
          :kinds="adviceKinds"
          :can-ask="() => Object.keys(adviceTexts?.() ?? {}).length > 0"
          :advise-options="() => ({ texts: adviceTexts?.() ?? {} })"
          :fields="adviceFields"
          :field-label="fieldLabel"
          :suggest="suggest"
          :title="$t('ai.assist.advice_title')"
          :testid="`${testid}-advise`"
          @apply="emit('apply', $event)"
        />
        <div v-if="translateShown && !unsaved" class="row items-center q-gutter-sm">
          <q-btn
            outline
            no-caps
            color="primary"
            icon="ph:translate"
            :label="$t('ai.translation.propose')"
            :loading="translationAi.busy.value"
            :data-testid="`${testid}-translate`"
            @click="onTranslate()"
          />
          <span v-if="translationAi.busy.value" class="text-caption text-subtle">{{ $t('ai.generating') }}</span>
        </div>
        <AppNotice v-if="translationAi.error.value" tone="error" dense>
          {{ translationAi.error.value }}
        </AppNotice>
      </q-card-section>
    </q-card>
  </q-dialog>
</template>

<script setup lang="ts">
/**
 * The AI help of a form of lot 6, step 2 (configurations, categories,
 * pages, homepage sections and SEO, characteristic labels), in one button:
 * a dialog with the draft panel (`fill`; `fields` for one field's own
 * button), the advice panel (`adviceKinds`), the translation, and the
 * review of what was proposed (`AiDraftCompare`).
 *
 * An accepted draft is saved by the server through the form's own save:
 * `accepted` gives the kept texts (and their language) so the form shows
 * them without reloading. While the form around (`useAiForm`) holds
 * unsaved edits, no draft is asked for, reviewed or accepted: « save
 * first ». A field's own button reviews only a draft of its own field; one
 * waiting on other fields is reviewed from the form's button. An advice
 * never saves: `apply` puts proposed texts into the form, `suggest` a
 * correction. Errors come from the shared catalogue (`useAiAssist`,
 * `useAiTranslation`), never from the server.
 */
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useQuasar } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';

import AiDraftCompare from '@/components/AiDraftCompare.vue';
import AiAssistButton from '@/components/ai/AiAssistButton.vue';
import AiAssistPanel from '@/components/ai/AiAssistPanel.vue';
import { useAiAssist, type AiFields } from '@/composables/useAiAssist';
import { useAiForm } from '@/composables/useAiForm';
import { useAiTranslation } from '@/composables/useAiTranslation';
import { useAiContentTypesStore } from '@/stores/aiContentTypes';
import { useShopConfigStore } from '@/stores/shopConfig';
import { draftWithin, keptTexts, takeRegenerate } from '@/utils/aiAssist';

defineOptions({ inheritAttrs: false });

const props = withDefaults(
  defineProps<{
    entityType: string;
    entityId: string | null | undefined;
    fieldLabel: (field: string) => string;
    /** Ask for these fields only (a field's own button). */
    fields?: readonly string[] | null;
    /** A small round icon (a field's own button). */
    compact?: boolean;
    label?: string | undefined;
    /** No draft (a legal page): `fillRefusedKey` says why. */
    noFill?: boolean;
    fillRefusedKey?: string;
    /** The advice kinds offered (the type's own, as the server lists them). */
    adviceKinds?: readonly string[];
    /** The texts the form holds, for an advice. */
    adviceTexts?: () => Record<string, string>;
    adviceFields?: readonly string[];
    suggest?: ((field: string, original: string, replacement: string) => boolean) | undefined;
    /** Offer the translation (the type must be translatable). */
    translate?: boolean;
    /** Only the translation (a characteristic's label). */
    translateOnly?: boolean;
    testid?: string;
  }>(),
  {
    fields: null,
    compact: false,
    noFill: false,
    adviceKinds: () => [],
    adviceFields: () => [],
    translate: false,
    translateOnly: false,
    testid: 'ai-text',
  },
);
const emit = defineEmits<{
  /** Texts saved by the server: `lang` is the shop's for a draft. */
  accepted: [
    payload: { mode: 'write' | 'translate'; lang: string; fields: Record<string, string> },
  ];
  /** Proposed texts of an advice, to put into the form. */
  apply: [payload: { lang: string; fields: Record<string, string> }];
}>();

const { t } = useI18n();
const $q = useQuasar();
const contentTypes = useAiContentTypesStore();
const shopConfig = useShopConfigStore();
const moduleOn = computed(() => shopConfig.moduleOn('ai_writing'));
const assist = useAiAssist(props.entityType);
const adviceAi = useAiAssist(props.entityType);
const translationAi = useAiTranslation(props.entityType);
const open = ref(false);
const form = useAiForm();
/** The form holds unsaved edits: « save first » (an advice stays open). */
const unsaved = computed(() => open.value && !!form?.isDirty());
/** A field's own button found a draft waiting on other fields. */
const otherDraft = ref(false);

const descriptor = computed(() => contentTypes.descriptor(props.entityType));
const allows = (mode: string) => !descriptor.value || descriptor.value.modes.includes(mode);
const fillShown = computed(() => !props.noFill && allows('fill'));
const adviceShown = computed(
  () => !props.fields?.length && props.adviceKinds.length > 0 && allows('advise'),
);
const translateShown = computed(
  () =>
    (props.translate || props.translateOnly) &&
    !props.fields?.length &&
    descriptor.value?.translatable !== false,
);
/** The translation-only button: hidden when the module is off or the
 * server does not offer the type to this user. */
const translateButtonShown = computed(
  () => moduleOn.value && descriptor.value !== null && translateShown.value,
);
/** « Also propose the translation » once a draft is accepted. */
const translatableAfter = computed(() => translateShown.value);
const buttonMode = computed(() => (fillShown.value ? 'fill' : 'advise'));
const busy = computed(() => assist.busy.value || adviceAi.busy.value || translationAi.busy.value);
const heading = computed(() => {
  if (translationAi.draft.value) return t('ai.translation.compare_title');
  if (assist.draft.value) return t('ai.compare_title');
  return t('ai.assist.title');
});

onMounted(() => {
  if (moduleOn.value) void contentTypes.load();
});

function openDialog() {
  if (!props.entityId) return;
  open.value = true;
  otherDraft.value = false;
  if (fillShown.value) void loadOpen(props.entityId);
  if (translateShown.value) void translationAi.loadOpen(props.entityId);
}

async function loadOpen(entityId: string) {
  const found = await assist.loadOpen(entityId);
  if (draftWithin(found, props.fields)) return;
  assist.draft.value = null;
  otherDraft.value = true;
}

/** The accepted texts are now the stored ones: the form is saved again. */
function formSaved() {
  form?.take();
}

function onHide() {
  assist.stop();
  adviceAi.stop();
}

async function onRegenerate(instructions?: string, humanFacts?: string) {
  if (!props.entityId || unsaved.value) return;
  await assist.generate(props.entityId, {
    ...takeRegenerate(assist.inputs, instructions, humanFacts),
    force: assist.inputs.force,
    fields: props.fields ?? null,
  });
}

async function onAccept(fields: AiFields, force: boolean, translate: boolean) {
  if (unsaved.value) return;
  const lang = assist.draft.value?.lang ?? '';
  if (!(await assist.accept(fields, force, translate))) return;
  emit('accepted', { mode: 'write', lang, fields: keptTexts(fields) });
  formSaved();
  $q.notify({ type: 'positive', message: t('ai.assist.accepted') });
  if (assist.translationQueued.value) {
    $q.notify({ type: 'info', message: t('ai.translation.queued') });
  } else if (assist.translationError.value) {
    $q.notify({ type: 'warning', message: assist.translationError.value });
  }
  open.value = false;
}

async function onReject() {
  if (!(await assist.reject())) return;
  $q.notify({ type: 'info', message: t('ai.rejected') });
}

async function onTranslate(instructions?: string) {
  if (!props.entityId || unsaved.value) return;
  await translationAi.generate(props.entityId, { instructions: instructions ?? '' });
}

async function onTranslationAccept(fields: AiFields) {
  if (unsaved.value) return;
  const lang = translationAi.draft.value?.lang ?? '';
  if (!(await translationAi.accept(fields))) return;
  emit('accepted', { mode: 'translate', lang, fields: keptTexts(fields) });
  formSaved();
  $q.notify({ type: 'positive', message: t('ai.translation.accepted') });
  open.value = false;
}

async function onTranslationReject() {
  if (!(await translationAi.reject())) return;
  $q.notify({ type: 'info', message: t('ai.rejected') });
}
</script>

<style scoped>
.ai-text-assist {
  width: min(960px, 96vw);
  max-width: 96vw;
}
</style>
