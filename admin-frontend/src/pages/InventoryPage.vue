<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('inventory.title')">
      <template #actions>
        <q-btn
          flat
          no-caps
          icon="ph:arrow-clockwise"
          :label="$t('common.refresh')"
          :loading="loading"
          @click="load"
        />
      </template>
    </PageHeader>
    <p class="admin-hint">
      {{ restockOnly ? $t('inventory.restock_intro') : $t('inventory.intro') }}
    </p>

    <div v-if="error || notice" class="admin-notices">
      <AppNotice v-if="error" tone="error" dense>{{ error }}</AppNotice>
      <AppNotice v-if="notice" tone="success" dense>{{ notice }}</AppNotice>
    </div>

    <div class="admin-toolbar">
      <q-input
        v-model="search"
        outlined
        dense
        clearable
        debounce="400"
        :label="$t('inventory.search')"
        style="min-width: 280px"
        @update:model-value="onFilterChange"
      >
        <template #prepend><q-icon name="ph:magnifying-glass" /></template>
      </q-input>
      <q-toggle
        v-if="!restockOnly"
        v-model="onlyLocal"
        :label="$t('inventory.local_only')"
        @update:model-value="onFilterChange"
      />
      <q-toggle
        v-model="restockOnly"
        :label="$t('inventory.restock_only')"
        data-testid="inventory-restock-only"
        @update:model-value="onFilterChange"
      >
        <q-badge
          v-if="restockPending.count > 0"
          rounded
          color="warning"
          text-color="dark"
          class="q-ml-xs"
        >
          {{ restockPending.count }}
        </q-badge>
      </q-toggle>
    </div>

    <q-table
      :rows="rows"
      :columns="restockOnly ? restockColumns : columns"
      row-key="product_id"
      flat
      bordered
      :loading="loading"
      v-model:pagination="pagination"
      :rows-per-page-options="[25, 50, 100]"
      @request="onRequest"
    >
      <template #body-cell-supplier="props">
        <q-td :props="props">
          <template v-if="props.row.is_supplier_managed">
            <q-chip dense size="sm" icon="ph:arrows-clockwise">
              {{ props.row.supplier_name || $t('inventory.supplier') }}
            </q-chip>
            <span class="font-mono">{{ formatQty(props.row.supplier_quantity) }}</span>
          </template>
          <span v-else class="text-subtle">—</span>
        </q-td>
      </template>
      <template #body-cell-local="props">
        <q-td :props="props">
          <span
            class="font-mono"
            :class="Number(props.row.local_quantity) > 0 ? 'text-weight-bold' : 'text-subtle'"
          >
            {{ formatQty(props.row.local_quantity) }}
          </span>
        </q-td>
      </template>
      <template #body-cell-threshold="props">
        <q-td :props="props">
          <span class="font-mono">{{ props.row.threshold }}</span>
          <span v-if="props.row.threshold_is_default" class="text-subtle">
            ({{ $t('inventory.restock_default') }})</span
          >
        </q-td>
      </template>
      <template #body-cell-target="props">
        <q-td :props="props">
          <span class="font-mono">{{ props.row.target }}</span>
          <span v-if="props.row.target_is_default" class="text-subtle">
            ({{ $t('inventory.restock_default') }})</span
          >
        </q-td>
      </template>
      <template #body-cell-to_order="props">
        <q-td :props="props">
          <span class="font-mono text-weight-bold">{{ formatQty(props.row.to_order) }}</span>
        </q-td>
      </template>
      <template #body-cell-actions="props">
        <q-td :props="props" align="right">
          <q-btn
            flat
            dense
            no-caps
            icon="ph:sliders-horizontal"
            :label="$t('inventory.adjust')"
            @click="openAdjust(props.row)"
          />
        </q-td>
      </template>
      <template #no-data>
        <div class="full-width text-center text-subtle q-pa-md">
          {{ restockOnly ? $t('inventory.restock_none') : $t('inventory.none') }}
        </div>
      </template>
    </q-table>

    <!-- Adjust dialog -->
    <q-dialog v-model="adjustDialog">
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">{{ $t('inventory.adjust_title') }}</h2>
          <p class="app-dialog__text">{{ adjustTarget?.product_name }}</p>
        </q-card-section>
        <q-form @submit.prevent="submitAdjust">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
            <AppNotice v-if="adjustTarget?.is_supplier_managed" tone="info" dense>
              {{
                $t('inventory.synced_notice', {
                  supplier: adjustTarget?.supplier_name || $t('inventory.supplier'),
                })
              }}
            </AppNotice>
            <q-input
              v-model="adjustQuantity"
              :label="$t('inventory.new_qty')"
              type="number"
              min="0"
              step="1"
              outlined
              dense
              autofocus
              :rules="[
                (v) => (v !== null && v !== '' && Number(v) >= 0) || $t('inventory.qty_rule'),
              ]"
            />
            <q-input
              v-model="adjustReason"
              :label="$t('inventory.reason')"
              outlined
              dense
              :rules="[(v) => (!!v && v.trim().length >= 3) || $t('inventory.reason_rule')]"
              :hint="$t('inventory.reason_hint')"
            />
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn flat no-caps :label="$t('common.cancel')" v-close-popup />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :label="$t('common.save')"
              :loading="saving"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>
  </q-page>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { computed, onMounted, ref } from 'vue';
import { useRoute } from 'vue-router';
import type { QTableColumn } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import PageHeader from '@/components/PageHeader.vue';
import {
  adjustInventory,
  listInventory,
  listRestock,
  type InventoryItem,
  type RestockItem,
} from '@/api/inventory';
import { extractApiError } from '@/api/errors';
import { useRestockPendingStore } from '@/stores/restockPending';
import { restockAsInventoryItem } from '@/utils/restock';

const { t } = useI18n();
const route = useRoute();
const restockPending = useRestockPendingStore();

const rows = ref<(InventoryItem | RestockItem)[]>([]);
/** « À réapprovisionner »: the products at or below their restock threshold
 *  (the daily e-mail links here with `?restock=1`). */
const restockOnly = ref(route.query.restock === '1');
const salesWindowDays = ref(90);
const loading = ref(false);
const error = ref<string | null>(null);
const notice = ref<string | null>(null);
const search = ref<string | null>(null);
const onlyLocal = ref(false);
const pagination = ref({ page: 1, rowsPerPage: 50, rowsNumber: 0 });

const columns = computed<QTableColumn[]>(() => [
  { name: 'name', label: t('inventory.col_product'), field: 'product_name', align: 'left' },
  {
    name: 'supplier',
    label: t('inventory.col_supplier'),
    field: 'supplier_quantity',
    align: 'left',
  },
  { name: 'local', label: t('inventory.col_local'), field: 'local_quantity', align: 'left' },
  { name: 'actions', label: '', field: 'product_id', align: 'right' },
]);

const restockColumns = computed<QTableColumn[]>(() => [
  { name: 'name', label: t('inventory.col_product'), field: 'product_name', align: 'left' },
  { name: 'local', label: t('inventory.col_local'), field: 'local_quantity', align: 'left' },
  {
    name: 'threshold',
    label: t('inventory.restock_col_threshold'),
    field: 'threshold',
    align: 'left',
  },
  { name: 'target', label: t('inventory.restock_col_target'), field: 'target', align: 'left' },
  {
    name: 'to_order',
    label: t('inventory.restock_col_to_order'),
    field: 'to_order',
    align: 'left',
  },
  {
    name: 'sold',
    label: t('inventory.restock_col_sold', { days: salesWindowDays.value }),
    field: 'sold_90d',
    align: 'left',
  },
  { name: 'actions', label: '', field: 'product_id', align: 'right' },
]);

function formatQty(raw: string): string {
  const n = Number.parseFloat(raw);
  return Number.isFinite(n) ? String(n) : raw;
}

async function load() {
  loading.value = true;
  error.value = null;
  try {
    const { page, rowsPerPage } = pagination.value;
    if (restockOnly.value) {
      const res = await listRestock({
        search: search.value?.trim() || undefined,
        skip: (page - 1) * rowsPerPage,
        limit: rowsPerPage,
      });
      rows.value = res.data;
      salesWindowDays.value = res.sales_window_days;
      pagination.value.rowsNumber = res.count;
      return;
    }
    const res = await listInventory({
      search: search.value?.trim() || undefined,
      only_local: onlyLocal.value || undefined,
      skip: (page - 1) * rowsPerPage,
      limit: rowsPerPage,
    });
    rows.value = res.data;
    pagination.value.rowsNumber = res.count;
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    loading.value = false;
  }
}

function onFilterChange() {
  pagination.value.page = 1;
  void load();
}

function onRequest(props: { pagination: { page: number; rowsPerPage: number } }) {
  pagination.value.page = props.pagination.page;
  pagination.value.rowsPerPage = props.pagination.rowsPerPage;
  void load();
}

// --- Adjust ---
const adjustDialog = ref(false);
const adjustTarget = ref<InventoryItem | null>(null);
const adjustQuantity = ref<string>('0');
const adjustReason = ref('');
const saving = ref(false);
const dialogError = ref<string | null>(null);

function openAdjust(row: InventoryItem | RestockItem) {
  const item = 'threshold' in row ? restockAsInventoryItem(row) : row;
  adjustTarget.value = item;
  adjustQuantity.value = formatQty(item.local_quantity);
  adjustReason.value = '';
  dialogError.value = null;
  adjustDialog.value = true;
}

async function submitAdjust() {
  if (!adjustTarget.value) return;
  saving.value = true;
  dialogError.value = null;
  try {
    await adjustInventory({
      product_id: adjustTarget.value.product_id,
      place_id: adjustTarget.value.place_id,
      quantity: adjustQuantity.value,
      reason: adjustReason.value.trim(),
    });
    adjustDialog.value = false;
    notice.value = t('inventory.adjusted');
    void restockPending.refresh();
    await load();
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('inventory.adjust_failed');
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>
