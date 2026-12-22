<template>
  <q-page class="admin-page">
    <PageHeader :title="title" :hint="hint">
      <template v-if="slots.hint" #hint><slot name="hint" /></template>
      <template v-if="slots.actions || refresh || newLabel" #actions>
        <slot name="actions" />
        <q-btn
          v-if="refresh"
          flat
          no-caps
          icon="ph:arrow-clockwise"
          :label="$t('common.refresh')"
          :loading="resource.loading.value"
          @click="resource.load"
        />
        <q-btn
          v-if="newLabel"
          color="primary"
          unelevated
          no-caps
          icon="ph:plus"
          :label="newLabel"
          :data-testid="newTestid ?? testId('new')"
          @click="resource.openCreate()"
        />
      </template>
    </PageHeader>

    <div v-if="resource.error.value || resource.notice.value" class="admin-notices">
      <AppNotice v-if="resource.error.value" tone="error" dense>{{
        resource.error.value
      }}</AppNotice>
      <AppNotice v-if="resource.notice.value" tone="success" dense>{{
        resource.notice.value
      }}</AppNotice>
    </div>

    <slot name="intro" />

    <slot v-if="slots.list" name="list" :rows="shownRows" />
    <q-table
      v-else
      :rows="shownRows"
      :columns="columns"
      :row-key="rowKey ?? 'id'"
      :loading="resource.loading.value"
      flat
      bordered
      :rows-per-page-options="[0]"
      hide-pagination
    >
      <template v-for="name in pageCells()" :key="name" #[name]="cell">
        <slot :name="name" v-bind="cell" />
      </template>
      <template v-for="name in linkCell()" :key="name" #[name]="cell">
        <q-td :props="cell">
          <RowLink :title="String(cell.value ?? '')" @open="edit(cell.row)">{{
            cell.value
          }}</RowLink>
        </q-td>
      </template>
      <template v-if="!slots['body-cell-actions']" #body-cell-actions="cell">
        <q-td :props="cell" class="no-wrap">
          <q-btn
            v-if="canEdit?.(cell.row) ?? true"
            :aria-label="editText"
            flat
            round
            dense
            icon="ph:pencil-simple"
            @click="edit(cell.row)"
          >
            <q-tooltip>{{ editText }}</q-tooltip>
          </q-btn>
          <slot name="row-actions" :row="cell.row" />
          <q-btn
            v-if="resource.removable && (canRemove?.(cell.row) ?? true)"
            :aria-label="removeText"
            flat
            round
            dense
            icon="ph:trash"
            color="negative"
            @click="resource.remove(cell.row)"
          >
            <q-tooltip>{{ removeText }}</q-tooltip>
          </q-btn>
        </q-td>
      </template>
      <template #no-data>
        <div class="full-width text-center text-subtle q-pa-md">{{ emptyLabel }}</div>
      </template>
    </q-table>

    <q-dialog
      :model-value="resource.dialog.value"
      :persistent="resource.guard.persistent.value"
      @update:model-value="resource.guard.onToggle"
    >
      <q-card class="app-dialog" :class="dialogClass" :data-testid="testId('dialog')">
        <q-card-section
          class="app-dialog__head"
          :class="{ 'row items-center no-wrap q-gutter-x-sm': slots['dialog-tools'] }"
        >
          <h2 class="app-dialog__title" :class="{ col: slots['dialog-tools'] }">
            {{ dialogTitle }}
          </h2>
          <slot name="dialog-tools" />
        </q-card-section>
        <q-form @submit.prevent="resource.submit">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="resource.dialogError.value" tone="error" dense>{{
              resource.dialogError.value
            }}</AppNotice>
            <slot
              name="form"
              :form="resource.form"
              :is-new="resource.isNew.value"
              :editing="resource.editing.value"
            />
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn
              flat
              no-caps
              :label="$t('common.cancel')"
              @click="resource.guard.requestClose()"
            />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :label="saveLabel ?? $t('common.save')"
              :loading="resource.saving.value"
              :data-testid="testId('save')"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>
  </q-page>
</template>

<script setup lang="ts" generic="T extends object, F extends object">
/**
 * A CRUD screen (`useResource`): the header with its « New » and refresh
 * buttons, the error and success notices, the table (or the page's own
 * `#list`), and the create / edit dialog with its unsaved-changes guard.
 *
 * Table: the cells of `linkColumn` open the record (`RowLink`), the
 * `actions` column holds the edit pencil, the page's `#row-actions` and, when
 * the resource deletes, the trash. Any `#body-cell-<name>` slot of the page
 * goes to the table as is (it overrides those two).
 *
 * `testid`: prefix of the « New » button, the dialog and its save button
 * (`<testid>-new`, `<testid>-dialog`, `<testid>-save`) for the end-to-end
 * tests; `new-testid` names the « New » button otherwise.
 */
import { computed } from 'vue';
import type { QTableColumn, QTableSlots } from 'quasar';
import { useI18n } from 'vue-i18n';
import AppNotice from '@app/ui/AppNotice.vue';

import PageHeader from '@/components/PageHeader.vue';
import RowLink from '@/components/table/RowLink.vue';
import type { Resource } from '@/composables/useResource';

type CellSlot = `body-cell-${string}`;
type CellScope<R> = Omit<Parameters<QTableSlots['body-cell']>[0], 'row'> & { row: R };

const props = defineProps<{
  title: string;
  hint?: string | undefined;
  resource: Resource<T, F>;
  columns?: QTableColumn[] | undefined;
  /** The rows shown, when the page filters them (default: all the resource's). */
  rows?: T[] | undefined;
  rowKey?: string | undefined;
  /** The column whose cells open the record (its name). */
  linkColumn?: string | undefined;
  emptyLabel?: string | undefined;
  /** Shows the « New » button. */
  newLabel?: string | undefined;
  refresh?: boolean;
  testid?: string | undefined;
  /** The « New » button's test id, when it is not `<testid>-new`. */
  newTestid?: string | undefined;
  dialogTitle: string;
  dialogClass?: string | undefined;
  saveLabel?: string | undefined;
  editLabel?: string | undefined;
  removeLabel?: string | undefined;
  /** Rows without the edit pencil (or the trash) return false. */
  canEdit?: ((row: T) => boolean) | undefined;
  canRemove?: ((row: T) => boolean) | undefined;
}>();

const slots = defineSlots<{
  hint?: () => unknown;
  /** Filters (a toggle…), left of Refresh and « New ». */
  actions?: () => unknown;
  /** Between the notices and the table (figures, explanations). */
  intro?: () => unknown;
  /** Replaces the table. */
  list?: (scope: { rows: T[] }) => unknown;
  'row-actions'?: (scope: { row: T }) => unknown;
  /** Beside the dialog title (AI help…). */
  'dialog-tools'?: () => unknown;
  form?: (scope: { form: F; isNew: boolean; editing: T | null }) => unknown;
  [cell: CellSlot]: (scope: CellScope<T>) => unknown;
}>();

const { t } = useI18n();

const shownRows = computed(() => props.rows ?? props.resource.rows.value);
const editText = computed(() => props.editLabel ?? t('common.edit'));
const removeText = computed(() => props.removeLabel ?? t('common.delete'));

// Read at each render: `slots` is not reactive, a computed would keep the first answer.
/** The page's own cells, handed to the table as they are. */
function pageCells(): CellSlot[] {
  return Object.keys(slots).filter((name): name is CellSlot => name.startsWith('body-cell-'));
}
/** The record's name cell (none or one), unless the page draws it. */
function linkCell(): CellSlot[] {
  if (!props.linkColumn) return [];
  const name: CellSlot = `body-cell-${props.linkColumn}`;
  return slots[name] ? [] : [name];
}

function edit(row: T): void {
  props.resource.openEdit(row);
}

function testId(suffix: string): string | undefined {
  return props.testid ? `${props.testid}-${suffix}` : undefined;
}
</script>
