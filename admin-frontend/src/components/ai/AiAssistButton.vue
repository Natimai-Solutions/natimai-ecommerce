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
    icon="ph:sparkle"
    :label="compact ? undefined : (label ?? $t('ai.propose'))"
    :aria-label="label ?? $t('ai.propose')"
    :disable="busy || state === 'disabled'"
    @click="emit('click')"
  >
    <q-tooltip v-if="state === 'disabled'">{{ $t('ai.assist.save_first') }}</q-tooltip>
    <q-tooltip v-else-if="compact">{{ label ?? $t('ai.propose') }}</q-tooltip>
  </q-btn>
</template>

<script setup lang="ts">
/**
 * The « Aide IA » button of any form (lot 6): shown only when the module is
 * on and the server offers `mode` on `entityType` to the current user;
 * disabled until the entity is saved (the help reads the saved record).
 * `compact`: a small round icon, for one field (its label in a tooltip).
 */
import { computed, onMounted } from 'vue';

import { useAiContentTypesStore } from '@/stores/aiContentTypes';
import { useShopConfigStore } from '@/stores/shopConfig';
import { aiButtonState, type AiMode } from '@/utils/aiAssist';

defineOptions({ inheritAttrs: false });

const props = withDefaults(
  defineProps<{
    entityType: string;
    entityId: string | null | undefined;
    mode?: AiMode;
    label?: string | undefined;
    busy?: boolean;
    compact?: boolean;
  }>(),
  { mode: 'fill', busy: false, compact: false },
);
const emit = defineEmits<{ click: [] }>();

const shopConfig = useShopConfigStore();
const contentTypes = useAiContentTypesStore();
const moduleOn = computed(() => shopConfig.moduleOn('ai_writing'));

const state = computed(() =>
  aiButtonState(contentTypes.descriptor(props.entityType), {
    moduleOn: moduleOn.value,
    entityId: props.entityId,
    mode: props.mode,
  }),
);

onMounted(() => {
  if (moduleOn.value) void contentTypes.load();
});
</script>
