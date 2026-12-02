import { computed, onMounted, ref, toValue, watch, type MaybeRefOrGetter } from 'vue';

import { useAccessStore } from '@/stores/access';
import {
  browserStorage,
  choosableColumns,
  columnsStorageKey,
  currentSelectionText,
  readHiddenColumns,
  setColumnHidden,
  shouldOpenRow,
  visibleColumnNames,
  wantsNewTab,
  writeHiddenColumns,
  type ChoosableColumn,
  type ClosestLike,
} from '@/utils/tableView';

/**
 * Columns shown in a wide list, chosen by each staff member and remembered
 * in this browser (per user, per table). Bind `visibleColumns` to the
 * `q-table` and hand `options` / `hidden` to `ColumnChooser`.
 */
export function useColumnChooser<T extends ChoosableColumn>(
  table: string,
  columns: MaybeRefOrGetter<readonly T[]>,
  defaults: { hidden?: readonly string[] } = {},
) {
  const access = useAccessStore();
  const key = computed(() => columnsStorageKey(access.me?.id, table));
  const names = computed(() => toValue(columns).map((c) => c.name));
  const defaultHidden = () => [...(defaults.hidden ?? [])];
  const hidden = ref<string[]>(defaultHidden());

  function load() {
    hidden.value = readHiddenColumns(browserStorage(), key.value, names.value) ?? defaultHidden();
  }

  onMounted(() => {
    void access.load();
    load();
  });
  // Another user signs in, or a column appears later (a module's column
  // known once the configuration is loaded): the stored choice is read again.
  watch([key, () => names.value.join(',')], load);

  function setHidden(name: string, hide: boolean) {
    hidden.value = setColumnHidden(toValue(columns), hidden.value, name, hide);
    writeHiddenColumns(browserStorage(), key.value, hidden.value);
  }

  function reset() {
    hidden.value = defaultHidden();
    writeHiddenColumns(browserStorage(), key.value, null);
  }

  return {
    hidden,
    visibleColumns: computed(() => visibleColumnNames(toValue(columns), hidden.value)),
    options: computed(() => choosableColumns(toValue(columns))),
    setHidden,
    reset,
  };
}

/**
 * `@row-click` handler opening the record, unless the click landed on
 * something with its own action (checkbox, button, field, image…). Keyboard
 * users reach the same action through the row's link (`RowLink`).
 *
 * `href`: the record's own page, for a list whose rows lead to one — a
 * Ctrl / Cmd / Shift click then opens it in a new tab, as on a link, and the
 * list stays as it is.
 */
export function useRowOpen<Row>(open: (row: Row) => void, href?: (row: Row) => string) {
  return (event: Event, row: Row) => {
    if (!shouldOpenRow(event.target as ClosestLike | null, currentSelectionText())) return;
    if (href && wantsNewTab(event as MouseEvent)) {
      window.open(href(row), '_blank', 'noopener');
      return;
    }
    open(row);
  };
}
