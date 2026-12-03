<template>
  <q-btn
    v-if="state !== 'hidden'"
    v-bind="$attrs"
    :outline="!compact"
    :flat="compact"
    :round="compact"
    :dense="compact"
    no-caps
    color="primary"
    icon="ph:image"
    :label="compact ? undefined : (label ?? $t('ai.images.open'))"
    :aria-label="label ?? $t('ai.images.open')"
    :disable="busy || state === 'disabled'"
    :data-testid="`${testid}-open`"
    @click="openDialog"
  >
    <q-tooltip v-if="state === 'disabled'">{{ $t('ai.assist.save_first') }}</q-tooltip>
    <q-tooltip v-else-if="compact">{{ label ?? $t('ai.images.open') }}</q-tooltip>
  </q-btn>

  <q-dialog v-model="open" @hide="onHide">
    <q-card class="ai-image-assist" :data-testid="`${testid}-dialog`">
      <q-card-section class="row items-center no-wrap">
        <div class="text-h6 col">{{ heading }}</div>
        <q-btn v-close-popup flat round dense icon="ph:x" :aria-label="$t('ai.close')" />
      </q-card-section>

      <!-- The French alternative text first: the English one translates it. -->
      <q-card-section v-if="assist.draft.value && !unsaved">
        <AppNotice v-if="assist.error.value" tone="error" dense class="q-mb-sm">
          {{ assist.error.value }}
        </AppNotice>
        <AiDraftCompare
          :draft="assist.draft.value"
          :busy="assist.busy.value || assist.accepting.value"
          :can-force="assist.canForce.value"
          :field-label="altLabel"
          @accept="onAccept"
          @reject="onReject"
          @regenerate="onRegenerate"
        />
      </q-card-section>

      <q-card-section v-else-if="translationAi.draft.value && !unsaved">
        <AppNotice v-if="translationAi.error.value" tone="error" dense class="q-mb-sm">
          {{ translationAi.error.value }}
        </AppNotice>
        <AiDraftCompare
          :draft="translationAi.draft.value"
          :busy="translationAi.busy.value || translationAi.accepting.value"
          :field-label="altLabel"
          @accept="onTranslationAccept"
          @reject="onTranslationReject"
          @regenerate="onRegenerate"
        />
      </q-card-section>

      <q-card-section v-else class="q-gutter-y-md">
        <AppNotice
          v-if="altBlockedKey"
          tone="warning"
          dense
          :data-testid="`${testid}-alt-blocked`"
          >{{ $t(altBlockedKey) }}</AppNotice
        >
        <AiAssistPanel
          v-if="panelActions.length"
          :assist="assist"
          :entity-id="entityId"
          mode="images"
          :kinds="panelActions"
          kind-label-key="ai.images.kind"
          kind-hint-key="ai.images.kind_hint"
          :alt-draft="altDraft"
          :alt-image-ids="altImageIds"
          :field-label="altLabel"
          :testid="`${testid}-panel`"
        />
      </q-card-section>
    </q-card>
  </q-dialog>
</template>

<script setup lang="ts">
/**
 * The image help of a form (lot 6, step 3), in one button: a dialog with
 * the images tab of `AiAssistPanel` (the alternative text, or an advice on
 * the images: what a product sheet lacks, a placement plan, the check
 * before publishing). Claude reads the media library images only; it
 * never creates, fetches or changes one.
 *
 * An alternative text is two drafts: the French one (reviewed in
 * `AiDraftCompare`, saved by the server), then the English one, which
 * translates the French proposal: it is offered once the French one is
 * accepted unchanged. A user who cannot accept a draft gets the text as an
 * advice to copy. Errors come from the shared catalogue, never from the
 * server.
 *
 * The alternative text is written into the form around (`useAiForm`): it
 * is not offered while that form holds unsaved edits, nor while another
 * draft (a section's texts, their translation) waits on the entity, which
 * it would replace.
 */
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useQuasar } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';

import type { AiDraft } from '@/api/ai';
import AiDraftCompare from '@/components/AiDraftCompare.vue';
import AiAssistPanel from '@/components/ai/AiAssistPanel.vue';
import { useAiAssist, type AiFields } from '@/composables/useAiAssist';
import { useAiForm } from '@/composables/useAiForm';
import { useAiTranslation } from '@/composables/useAiTranslation';
import { useAiContentTypesStore } from '@/stores/aiContentTypes';
import { useShopConfigStore } from '@/stores/shopConfig';
import { imageActions, keptTexts, otherDraftWaiting } from '@/utils/aiAssist';

defineOptions({ inheritAttrs: false });

const props = withDefaults(
  defineProps<{
    entityType: string;
    entityId: string | null | undefined;
    /** Only these actions (`alt`, `sheet_images`…), among the type's. */
    only?: readonly string[] | null;
    /** The image an alternative text is written from (a section's). */
    altImageIds?: readonly string[] | null;
    label?: string | undefined;
    compact?: boolean;
    testid?: string;
  }>(),
  { only: null, altImageIds: null, compact: false, testid: 'ai-image' },
);
const emit = defineEmits<{
  /** An alternative text saved by the server (`lang`: its language). */
  accepted: [
    payload: { mode: 'write' | 'translate'; lang: string; fields: Record<string, string> },
  ];
}>();

const { t } = useI18n();
const $q = useQuasar();
const contentTypes = useAiContentTypesStore();
const shopConfig = useShopConfigStore();
const moduleOn = computed(() => shopConfig.moduleOn('ai_writing'));
const assist = useAiAssist(props.entityType);
const translationAi = useAiTranslation(props.entityType);
const open = ref(false);

const descriptor = computed(() => contentTypes.descriptor(props.entityType));
const actions = computed(() =>
  imageActions(descriptor.value).filter((a) => !props.only || props.only.includes(a)),
);
const altDraft = computed(() => !!descriptor.value?.image_alt && actions.value.includes('alt'));
const form = useAiForm();
/** The form holds unsaved edits: the alternative text waits. */
const unsaved = computed(() => open.value && altDraft.value && !!form?.isDirty());
/** Another draft waits on the entity (not an alternative text alone). */
const otherDraft = ref(false);
/** Why the alternative text is not offered now, if it is not. */
const altBlockedKey = computed(() => {
  if (!altDraft.value) return null;
  if (unsaved.value) return 'ai.assist.save_changes_first';
  return otherDraft.value ? 'ai.assist.other_draft_pending' : null;
});
const panelActions = computed(() =>
  altBlockedKey.value ? actions.value.filter((a) => a !== 'alt') : actions.value,
);
/** Hidden while the descriptors are unknown: the actions come from them. */
const state = computed(() => {
  if (!moduleOn.value || !descriptor.value || !actions.value.length) return 'hidden';
  return props.entityId ? 'ready' : 'disabled';
});
const busy = computed(() => assist.busy.value || translationAi.busy.value);
const heading = computed(() => {
  if (assist.draft.value) return t('ai.images.compare_title');
  if (translationAi.draft.value) return t('ai.translation.compare_title');
  return t('ai.images.title');
});

onMounted(() => {
  if (moduleOn.value) void contentTypes.load();
});

/** A draft of the alternative text only (a section has other drafts). */
function altOnly(draft: AiDraft | null): boolean {
  const keys = Object.keys(draft?.fields ?? {});
  return keys.length === 1 && keys[0] === 'alt';
}

function altLabel(field: string): string {
  return field === 'alt' || field === 'alt_en' ? t(`ai.images.field.${field}`) : field;
}

async function loadDrafts(entityId: string) {
  if (!altDraft.value) return;
  const [french, english] = await Promise.all([
    assist.loadOpen(entityId),
    translationAi.loadOpen(entityId),
  ]);
  // Another draft waits (a section's texts, their translation): reviewed
  // from the form's own button; an alternative text would replace it.
  otherDraft.value = otherDraftWaiting([french, english], ['alt']);
  if (!altOnly(french)) assist.draft.value = null;
  if (!altOnly(english)) translationAi.draft.value = null;
}

function openDialog() {
  if (!props.entityId) return;
  open.value = true;
  otherDraft.value = false;
  assist.reset();
  void loadDrafts(props.entityId);
}

function onHide() {
  assist.stop();
}

async function onRegenerate(instructions?: string) {
  if (!props.entityId || altBlockedKey.value) return;
  translationAi.draft.value = null;
  await assist.generate(props.entityId, {
    instructions: instructions ?? assist.inputs.instructions,
    imageIds: props.altImageIds,
  });
}

async function onAccept(fields: AiFields, force: boolean) {
  if (unsaved.value) return;
  const lang = assist.draft.value?.lang ?? '';
  if (!(await assist.accept(fields, force, false))) return;
  emit('accepted', { mode: 'write', lang, fields: keptTexts(fields) });
  form?.take();
  $q.notify({ type: 'positive', message: t('ai.images.accepted') });
  // The English text, written with the French one, comes next.
  if (props.entityId) {
    const english = await translationAi.loadOpen(props.entityId);
    if (altOnly(english)) return;
    translationAi.draft.value = null;
  }
  open.value = false;
}

async function onReject() {
  if (!(await assist.reject())) return;
  $q.notify({ type: 'info', message: t('ai.rejected') });
}

async function onTranslationAccept(fields: AiFields) {
  if (unsaved.value) return;
  const lang = translationAi.draft.value?.lang ?? '';
  if (!(await translationAi.accept(fields))) return;
  emit('accepted', { mode: 'translate', lang, fields: keptTexts(fields) });
  form?.take();
  $q.notify({ type: 'positive', message: t('ai.translation.accepted') });
  open.value = false;
}

async function onTranslationReject() {
  if (!(await translationAi.reject())) return;
  $q.notify({ type: 'info', message: t('ai.rejected') });
}
</script>

<style scoped>
.ai-image-assist {
  width: min(960px, 96vw);
  max-width: 96vw;
}
</style>
