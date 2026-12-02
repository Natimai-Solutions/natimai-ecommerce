<template>
  <q-item clickable v-close-popup :disable="disable" @click="emit('click')">
    <q-item-section avatar>
      <q-icon :name="icon" :color="danger ? 'negative' : undefined" />
    </q-item-section>
    <q-item-section :class="{ 'text-negative': danger }">{{ label }}</q-item-section>
  </q-item>
</template>

<script setup lang="ts">
/** One entry of a row's « … » menu (`RowActionsMenu`). */
defineProps<{
  icon: string;
  label: string;
  disable?: boolean;
  /** Destructive action (deactivate…): shown in red. */
  danger?: boolean;
}>();

const emit = defineEmits<{ click: [] }>();
</script>
