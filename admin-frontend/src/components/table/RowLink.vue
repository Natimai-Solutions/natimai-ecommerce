<template>
  <button
    type="button"
    class="row-link"
    :class="{ 'row-link--wrap': wrap }"
    :title="title"
    @click="emit('open')"
  >
    <slot />
  </button>
</template>

<script setup lang="ts">
/**
 * A record's name as a button opening it — the same action as the row's
 * edit button. In a table the whole row also opens the record with a mouse
 * (`useRowOpen`); this is the same action from the keyboard.
 *
 * `wrap`: let a long name wrap (lists, cards) instead of staying on one line.
 */
defineProps<{ title?: string; wrap?: boolean }>();

const emit = defineEmits<{ open: [] }>();
</script>

<style scoped lang="scss">
.row-link {
  all: unset;
  box-sizing: border-box;
  min-width: 0;
  max-width: 100%;
  cursor: pointer;
  font-weight: 500;
  color: inherit;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  border-radius: var(--n-radius-sm);

  &:hover {
    text-decoration: underline;
  }

  &:focus-visible {
    outline: 2px solid var(--n-accent);
    outline-offset: 2px;
  }
}

.row-link--wrap {
  white-space: normal;
  overflow-wrap: anywhere;
}
</style>
