<template>
  <button type="button" class="row-link" :title="title" @click="emit('open')">
    <slot />
  </button>
</template>

<script setup lang="ts">
/**
 * The row's identifier as a button: the whole row opens the record with a
 * mouse (`useRowOpen`), this is the same action from the keyboard.
 */
defineProps<{ title?: string }>();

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
</style>
