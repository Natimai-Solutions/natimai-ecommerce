<template>
  <button
    type="button"
    class="row-link"
    :class="{ 'row-link--wrap': wrap }"
    :title="wrap ? undefined : title"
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
 * `title`: the full name, shown as a tooltip when a long name is cut with an
 * ellipsis. Without `wrap` the name stays on one line and is cut at the
 * cell's width.
 * `wrap`: let a long name wrap (lists, cards) instead; nothing is cut then,
 * so `title` is ignored (a tooltip repeating the visible text is noise, and
 * some screen readers would read it twice).
 */
defineProps<{ title?: string; wrap?: boolean }>();

const emit = defineEmits<{ open: [] }>();
</script>

<style scoped lang="scss">
.row-link {
  all: unset;
  /* `all: unset` leaves the button inline, where max-width and
     text-overflow do nothing: inline-block makes the ellipsis work. */
  display: inline-block;
  vertical-align: bottom;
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
  display: inline;
  overflow: visible;
  white-space: normal;
  overflow-wrap: anywhere;
}
</style>
