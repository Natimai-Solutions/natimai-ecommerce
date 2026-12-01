<template>
  <q-btn
    flat
    dense
    round
    icon="ph:dots-three"
    :aria-label="label || $t('table.more_actions')"
    data-testid="row-actions"
  >
    <q-tooltip>{{ label || $t('table.more_actions') }}</q-tooltip>
    <q-menu anchor="bottom right" self="top right">
      <q-list dense class="row-actions-menu">
        <slot />
      </q-list>
    </q-menu>
  </q-btn>
</template>

<script setup lang="ts">
/**
 * The « … » menu at the end of a list row: the secondary actions, in a
 * narrow column (decision of 01/12/2026). Fill it with `RowAction` items.
 */
defineProps<{ label?: string }>();
</script>

<style scoped lang="scss">
.row-actions-menu {
  min-width: 200px;
}
</style>
