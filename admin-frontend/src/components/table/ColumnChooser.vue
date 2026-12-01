<template>
  <q-btn flat no-caps icon="ph:columns" :label="$t('table.columns')" data-testid="column-chooser">
    <q-menu anchor="bottom right" self="top right">
      <q-list dense class="column-chooser">
        <q-item-label header>{{ $t('table.columns_hint') }}</q-item-label>
        <q-item v-for="col in options" :key="col.name" tag="label" v-ripple>
          <q-item-section side>
            <q-checkbox
              dense
              :model-value="!hidden.includes(col.name)"
              :data-testid="`column-toggle-${col.name}`"
              @update:model-value="(shown: boolean) => emit('toggle', col.name, !shown)"
            />
          </q-item-section>
          <q-item-section>{{ col.label || col.name }}</q-item-section>
        </q-item>
        <q-separator />
        <q-item clickable v-close-popup @click="emit('reset')">
          <q-item-section avatar>
            <q-icon name="ph:arrow-counter-clockwise" />
          </q-item-section>
          <q-item-section>{{ $t('table.columns_reset') }}</q-item-section>
        </q-item>
      </q-list>
    </q-menu>
  </q-btn>
</template>

<script setup lang="ts">
import type { ChoosableColumn } from '@/utils/tableView';

/** Columns shown in a wide list: each staff member picks theirs (`useColumnChooser`). */
defineProps<{
  options: readonly ChoosableColumn[];
  hidden: readonly string[];
}>();

const emit = defineEmits<{
  toggle: [name: string, hide: boolean];
  reset: [];
}>();
</script>

<style scoped lang="scss">
.column-chooser {
  min-width: 220px;
}
</style>
