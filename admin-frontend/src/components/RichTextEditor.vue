<template>
  <div class="rich-text">
    <div v-if="label || target || $slots.toolbar" class="rich-text__head">
      <span v-if="label" class="rich-text__label">{{ label }}</span>
      <span class="rich-text__tools">
        <!-- Buttons of the form about this text (e.g. its AI help). -->
        <slot name="toolbar" />
        <AiTextAssist
          v-if="target"
          compact
          :entity-type="target.entityType"
          :entity-id="target.entityId"
          :fields="[target.field]"
          :field-label="aiFieldLabel"
          :label="$t('ai.assist.field_button')"
          :testid="`rich-text-ai-${target.field}`"
          @accepted="onAccepted"
        />
      </span>
    </div>
    <q-editor
      ref="editorRef"
      :model-value="modelValue"
      :min-height="minHeight"
      :toolbar="toolbar"
      :definitions="definitions"
      :readonly="readonly"
      @update:model-value="(value: string) => emit('update:modelValue', value)"
    />
    <MediaPicker v-model="pickerOpen" :kind="mediaKind" @select="insertImage" />
  </div>
</template>

<script setup lang="ts">
/**
 * Éditeur HTML de l'admin (pages du site, description longue des produits) :
 * mise en forme simple, liens, images de la médiathèque insérées au curseur.
 * Le HTML est nettoyé à l'affichage par la vitrine (DOMPurify).
 */
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import type { QEditor } from 'quasar';

import MediaPicker from '@/components/MediaPicker.vue';
import AiTextAssist from '@/components/ai/AiTextAssist.vue';
import type { MediaAsset, MediaKind } from '@/api/media';
import { useShopConfigStore } from '@/stores/shopConfig';
import { fieldAiTarget, type AiFieldTarget } from '@/utils/aiAssist';

const props = withDefaults(
  defineProps<{
    modelValue: string;
    label?: string;
    minHeight?: string;
    mediaKind?: MediaKind;
    readonly?: boolean;
    /** The AI help of this text (lot 6): a button asking for this field
     * only; none on a translation or when the module is off. */
    ai?: AiFieldTarget | null;
    aiFieldLabel?: (field: string) => string;
  }>(),
  {
    minHeight: '12rem',
    mediaKind: 'page',
    readonly: false,
    ai: null,
    aiFieldLabel: (field: string) => field,
  },
);
const emit = defineEmits<{
  'update:modelValue': [value: string];
  /** The AI proposal was accepted (the server saved it). */
  aiAccepted: [value: string];
}>();
defineSlots<{ toolbar?: () => unknown }>();

const shop = useShopConfigStore();
const target = computed(() =>
  props.readonly ? null : fieldAiTarget(props.ai, shop.config?.default_locale ?? 'fr'),
);

function onAccepted(payload: { mode: string; fields: Record<string, string> }) {
  const field = target.value?.field;
  const value = field ? payload.fields[field] : undefined;
  if (payload.mode !== 'write' || value === undefined) return;
  emit('update:modelValue', value);
  emit('aiAccepted', value);
}

const { t } = useI18n();
const editorRef = ref<QEditor | null>(null);
const pickerOpen = ref(false);

const toolbar = computed(() => [
  ['bold', 'italic', 'underline'],
  [{ label: t('pages.heading'), icon: 'title', list: 'no-icons', options: ['h2', 'h3', 'p'] }],
  ['unordered', 'ordered'],
  ['link', 'image', 'hr'],
  ['undo', 'redo'],
]);

const definitions = computed(() => ({
  image: {
    tip: t('pages.insert_image'),
    icon: 'image',
    label: t('pages.image'),
    handler: () => {
      // La position du curseur est gardée pour y insérer l'image au retour.
      editorRef.value?.caret.savePosition();
      pickerOpen.value = true;
    },
  },
}));

function escapeAttribute(value: string): string {
  return value.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
}

function insertImage(asset: MediaAsset) {
  const html =
    `<img src="${escapeAttribute(asset.url)}" srcset="${escapeAttribute(asset.srcset)}" ` +
    `sizes="(max-width: 767px) 100vw, 720px" width="${asset.width}" height="${asset.height}" ` +
    `alt="${escapeAttribute(asset.alt ?? '')}" loading="lazy">`;
  const editor = editorRef.value;
  if (!editor) return;
  editor.focus();
  editor.caret.restorePosition();
  editor.runCmd('insertHTML', html);
}
</script>

<style scoped lang="scss">
.rich-text__head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}
.rich-text__tools {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.rich-text__label {
  font-size: 12px;
  color: var(--n-ink-3);
}
</style>
