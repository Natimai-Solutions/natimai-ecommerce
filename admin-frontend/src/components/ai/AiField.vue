<template>
  <q-input v-bind="$attrs" :model-value="modelValue" @update:model-value="onInput">
    <template v-for="(_, name) in passSlots" #[name]="scope">
      <slot :name="name" v-bind="scope ?? {}" />
    </template>
    <template #append>
      <slot name="append" />
      <AiTextAssist
        v-if="target"
        compact
        :entity-type="target.entityType"
        :entity-id="target.entityId"
        :fields="[target.field]"
        :field-label="fieldLabel"
        :label="$t('ai.assist.field_button')"
        :testid="`${testid}-${target.field}`"
        @accepted="onAccepted"
      />
    </template>
  </q-input>
</template>

<script setup lang="ts">
/**
 * A plain text field (`QInput`, every attribute passed on) with its own AI
 * button in the `append` slot (lot 6): it asks for this field only
 * (`fields: [field]`) and, once the proposal is accepted, shows the saved
 * text. No button on a translation (`ai.lang` other than the shop's), when
 * the module is off or while the entity is not saved (disabled, « Enregistrez
 * d'abord »).
 */
import { computed, useSlots } from 'vue';

import AiTextAssist from '@/components/ai/AiTextAssist.vue';
import { useShopConfigStore } from '@/stores/shopConfig';
import { fieldAiTarget, type AiFieldTarget } from '@/utils/aiAssist';

defineOptions({ inheritAttrs: false });

const props = withDefaults(
  defineProps<{
    modelValue: string | number | null | undefined;
    ai?: AiFieldTarget | null;
    fieldLabel?: (field: string) => string;
    testid?: string;
  }>(),
  { ai: null, fieldLabel: (field: string) => field, testid: 'ai-field' },
);
const emit = defineEmits<{
  'update:modelValue': [value: string | number | null];
  /** The proposal was accepted (the server saved it). */
  accepted: [value: string];
}>();

const slots = useSlots();
const shop = useShopConfigStore();
const sourceLang = computed(() => shop.config?.default_locale ?? 'fr');
const target = computed(() => fieldAiTarget(props.ai, sourceLang.value));
const passSlots = computed(() =>
  Object.fromEntries(Object.entries(slots).filter(([name]) => name !== 'append')),
);

function onInput(value: string | number | null) {
  emit('update:modelValue', value);
}

function onAccepted(payload: { mode: string; fields: Record<string, string> }) {
  const field = target.value?.field;
  if (payload.mode !== 'write' || !field || payload.fields[field] === undefined) return;
  emit('update:modelValue', payload.fields[field]);
  emit('accepted', payload.fields[field]);
}
</script>
