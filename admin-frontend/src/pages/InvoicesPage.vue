<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('invoices.title')" :hint="$t('invoices.hint')">
      <template #actions>
        <q-btn
          flat
          no-caps
          icon="ph:arrow-clockwise"
          :label="$t('common.refresh')"
          :loading="loading"
          @click="load"
        />
        <q-btn
          flat
          no-caps
          icon="ph:shield-check"
          :label="$t('invoices.integrity_check')"
          :loading="checking"
          data-testid="invoices-integrity-check"
          @click="onCheckIntegrity"
        />
        <q-btn
          color="primary"
          unelevated
          no-caps
          icon="ph:download-simple"
          :label="$t('common.export_csv')"
          :loading="exporting"
          @click="onExport"
        />
      </template>
    </PageHeader>

    <div class="admin-toolbar">
      <q-select
        v-model="fiscalYear"
        :options="yearOptions"
        :label="$t('common.fiscal_year')"
        outlined
        dense
        emit-value
        map-options
        clearable
        @update:model-value="load"
      />
      <q-space />
      <ColumnChooser
        :options="columnView.options.value"
        :hidden="columnView.hidden.value"
        @toggle="columnView.setHidden"
        @reset="columnView.reset"
      />
    </div>

    <div v-if="error || notice || integrity" class="admin-notices">
      <AppNotice v-if="error" tone="error" dense>{{ error }}</AppNotice>
      <AppNotice v-if="notice" tone="info" dense>{{ notice }}</AppNotice>
      <AppNotice
        v-if="integrity"
        :tone="integrity.intact ? 'success' : 'error'"
        dense
        data-testid="invoices-integrity-result"
      >
        <template v-if="integrity.intact">
          {{ $t('invoices.integrity_ok', { n: integrityDocuments }) }}
          <template v-if="integrityUnsealed">
            {{ $t('invoices.integrity_unsealed', { n: integrityUnsealed }) }}
          </template>
        </template>
        <template v-else>
          {{ $t('invoices.integrity_broken') }}
          <ul class="q-my-xs q-pl-md">
            <li v-for="item in integrityBreaks" :key="`${item.number}-${item.reason}`">
              {{ item.number }} — {{ $t(`invoices.integrity_reason_${item.reason}`) }}
            </li>
          </ul>
        </template>
      </AppNotice>
    </div>

    <q-table
      :rows="rows"
      :columns="columns"
      :visible-columns="columnView.visibleColumns.value"
      row-key="id"
      :loading="loading"
      flat
      bordered
      dense
      :rows-per-page-options="[0]"
      hide-pagination
    >
      <template #body-cell-invoice_number="props">
        <q-td :props="props" class="font-mono">{{ props.value }}</q-td>
      </template>
      <template #body-cell-order_number="props">
        <q-td :props="props">
          <router-link
            :to="`/orders/${props.row.order_id}`"
            class="admin-link font-mono"
            :title="props.row.order_id"
            >{{ props.value }}</router-link
          >
        </q-td>
      </template>
      <template #body-cell-total_excl_tax="props">
        <q-td :props="props" class="font-mono">{{ props.value }}</q-td>
      </template>
      <template #body-cell-total_tax="props">
        <q-td :props="props" class="font-mono">{{ props.value }}</q-td>
      </template>
      <template #body-cell-total_incl_tax="props">
        <q-td :props="props" class="font-mono text-weight-medium">{{ props.value }}</q-td>
      </template>
      <template #body-cell-actions="props">
        <q-td :props="props" class="table-actions-cell">
          <RowActionsMenu :loading="downloadingId === props.row.id">
            <RowAction
              icon="ph:file-pdf"
              :label="$t('common.download_pdf')"
              :disable="downloadingId === props.row.id"
              data-testid="invoice-pdf"
              @click="onDownload(props.row)"
            />
            <RowAction
              icon="ph:receipt"
              :label="$t('common.open_order')"
              @click="openOrder(props.row)"
            />
          </RowActionsMenu>
        </q-td>
      </template>
      <template #no-data>
        <span class="text-subtle">{{
          $t('invoices.none', { suffix: fiscalYear ? $t('common.for_year') : '' })
        }}</span>
      </template>
    </q-table>

    <p v-if="rows.length" class="text-caption text-subtle q-mt-sm q-mb-none">
      {{ $t('invoices.count', { n: rows.length }) }}
    </p>
  </q-page>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { decimalsOf, formatDate, intlLocale } from '@app/utils';
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import type { QTableColumn } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import PageHeader from '@/components/PageHeader.vue';
import ColumnChooser from '@/components/table/ColumnChooser.vue';
import RowAction from '@/components/table/RowAction.vue';
import RowActionsMenu from '@/components/table/RowActionsMenu.vue';
import { useColumnChooser } from '@/composables/useTableView';
import {
  checkInvoicesIntegrity,
  downloadInvoicePdf,
  downloadInvoicesCsv,
  listInvoices,
  type IntegrityReport,
  type Invoice,
} from '@/api/invoices';
import { extractApiError } from '@/api/errors';

const { t } = useI18n();
const router = useRouter();

const rows = ref<Invoice[]>([]);
const loading = ref(false);
const exporting = ref(false);
const error = ref<string | null>(null);
const notice = ref<string | null>(null);
const downloadingId = ref<string | null>(null);
const fiscalYear = ref<number | null>(null);
const checking = ref(false);
const integrity = ref<IntegrityReport | null>(null);

const integrityDocuments = computed(() =>
  (integrity.value?.chains ?? []).reduce((sum, chain) => sum + chain.documents, 0),
);
const integrityUnsealed = computed(() =>
  (integrity.value?.chains ?? []).reduce((sum, chain) => sum + chain.documents - chain.sealed, 0),
);
const integrityBreaks = computed(() =>
  (integrity.value?.chains ?? []).flatMap((chain) => chain.breaks),
);

/** Current year plus the four previous ones — enough for an active shop. */
const yearOptions = computed(() => {
  const current = new Date().getFullYear();
  return Array.from({ length: 5 }, (_, index) => {
    const year = current - index;
    return { label: String(year), value: year };
  });
});

function formatAmount(value: string, currency: string): string {
  const amount = Number(value);
  if (Number.isNaN(amount)) return value;
  const digits = decimalsOf(currency);
  return `${amount.toLocaleString(intlLocale(), {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })} ${currency}`;
}

const columns = computed<QTableColumn<Invoice>[]>(() => [
  {
    name: 'invoice_number',
    label: t('invoices.col_number'),
    field: 'invoice_number',
    align: 'left',
    sortable: true,
    required: true,
  },
  {
    name: 'issued_at',
    label: t('invoices.col_issued'),
    field: (row) => formatDate(row.issued_at),
    align: 'left',
    sortable: true,
  },
  {
    name: 'order_number',
    label: t('invoices.col_order'),
    field: (row) => row.order_number ?? `#${row.order_id.slice(0, 8)}`,
    align: 'left',
  },
  {
    name: 'total_excl_tax',
    label: t('invoices.col_net'),
    field: (row) => formatAmount(row.total_excl_tax, row.currency),
    align: 'right',
  },
  {
    name: 'total_tax',
    label: t('invoices.col_tax'),
    field: (row) => formatAmount(row.total_tax, row.currency),
    align: 'right',
  },
  {
    name: 'total_incl_tax',
    label: t('invoices.col_gross'),
    field: (row) => formatAmount(row.total_incl_tax, row.currency),
    align: 'right',
  },
  { name: 'actions', label: '', field: 'id', align: 'right', required: true },
]);
// An invoice has no page or dialog of its own: no clickable row, the « … »
// menu holds the PDF and the order. The tax column is hidden by default
// (net and gross say it; the PDF and the CSV export carry it).
const columnView = useColumnChooser('invoices', columns, { hidden: ['total_tax'] });

function openOrder(invoice: Invoice) {
  void router.push(`/orders/${invoice.order_id}`);
}

async function load() {
  loading.value = true;
  error.value = null;
  try {
    const response = await listInvoices(
      fiscalYear.value ? { fiscal_year: fiscalYear.value } : undefined,
    );
    rows.value = response.data;
  } catch (err) {
    error.value = extractApiError(err) ?? t('invoices.load_failed');
  } finally {
    loading.value = false;
  }
}

async function onDownload(invoice: Invoice) {
  downloadingId.value = invoice.id;
  error.value = null;
  try {
    await downloadInvoicePdf(invoice);
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.pdf_failed');
  } finally {
    downloadingId.value = null;
  }
}

async function onExport() {
  exporting.value = true;
  error.value = null;
  notice.value = null;
  try {
    await downloadInvoicesCsv(fiscalYear.value);
    notice.value = t('common.export_done');
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.export_failed');
  } finally {
    exporting.value = false;
  }
}

async function onCheckIntegrity() {
  checking.value = true;
  error.value = null;
  integrity.value = null;
  try {
    integrity.value = await checkInvoicesIntegrity();
  } catch (err) {
    error.value = extractApiError(err) ?? t('invoices.integrity_failed');
  } finally {
    checking.value = false;
  }
}

onMounted(load);
</script>
