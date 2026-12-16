<template>
  <CrudPage
    :title="$t('customs.title')"
    :hint="$t('customs.hint')"
    :resource="resource"
    :columns="columns"
    row-key="category_id"
    refresh
    :empty-label="$t('customs.none')"
    :edit-label="$t('customs.set_rate')"
    :can-edit="(row) => !!row.category_id"
    :dialog-title="resource.editing.value?.category_name ?? $t('customs.category')"
  >
    <template #intro>
      <div v-if="report" class="customs-kpis">
        <div class="app-panel customs-kpi">
          <span class="customs-kpi__label">{{ $t('customs.kpi_publishable') }}</span>
          <span class="customs-kpi__value font-mono"
            >{{ report.publishable_count }} / {{ report.enriched_count }}</span
          >
          <span class="customs-kpi__hint">{{ $t('customs.kpi_publishable_hint') }}</span>
        </div>
        <div class="app-panel customs-kpi">
          <span class="customs-kpi__label">{{ $t('customs.kpi_no_rate') }}</span>
          <span
            class="customs-kpi__value font-mono"
            :class="report.blocked_customs_rate_unresolved ? 'text-negative' : 'text-positive'"
          >
            {{ report.blocked_customs_rate_unresolved }}
          </span>
          <span class="customs-kpi__hint">{{ $t('customs.kpi_no_rate_hint') }}</span>
        </div>
        <div class="app-panel customs-kpi">
          <span class="customs-kpi__label">{{ $t('customs.kpi_no_weight') }}</span>
          <span
            class="customs-kpi__value font-mono"
            :class="report.blocked_weight_missing ? 'text-negative' : 'text-positive'"
          >
            {{ report.blocked_weight_missing }}
          </span>
          <span class="customs-kpi__hint">{{ $t('customs.kpi_no_weight_hint') }}</span>
        </div>
      </div>
    </template>

    <template #body-cell-category_name="props">
      <q-td :props="props">
        <RowLink
          v-if="props.row.category_name && props.row.category_id"
          :title="props.row.category_name"
          @open="openEdit(props.row)"
          >{{ props.row.category_name }}</RowLink
        >
        <span v-else-if="props.row.category_name">{{ props.row.category_name }}</span>
        <span v-else class="text-subtle text-italic">{{ $t('customs.no_category') }}</span>
      </q-td>
    </template>
    <template #body-cell-rate="props">
      <q-td :props="props">
        <span
          v-if="!props.row.default_customs_rate_pct && props.row.inherited_rate"
          class="font-mono text-muted"
          >{{ props.row.inherited_rate }} %
          <span class="text-caption">{{
            $t('customs.inherited_from', { name: props.row.inherited_from })
          }}</span></span
        >
        <span v-else-if="props.row.default_customs_rate_pct" class="font-mono"
          >{{ props.row.default_customs_rate_pct }} %</span
        >
        <StatusTag v-else :label="$t('customs.undefined')" tone="danger" icon="ph:warning-circle" />
      </q-td>
    </template>
    <template #body-cell-product_count="props">
      <q-td :props="props" class="font-mono">{{ props.row.product_count }}</q-td>
    </template>
    <template #body-cell-blocked="props">
      <q-td :props="props">
        <StatusTag
          :label="String(props.row.blocked_count)"
          :tone="props.row.blocked_count ? 'danger' : 'ok'"
          :icon="props.row.blocked_count ? 'ph:eye-slash' : 'ph:check-circle'"
        />
      </q-td>
    </template>
    <template #row-actions="{ row }">
      <q-tooltip v-if="!row.category_id">
        {{ $t('customs.no_category_hint') }}
      </q-tooltip>
    </template>

    <template #form>
      <q-input
        v-model="form.rate"
        :label="$t('customs.rate')"
        :hint="$t('customs.rate_hint')"
        type="number"
        step="0.01"
        outlined
        dense
      />
      <p class="admin-hint q-mb-none">
        <!-- eslint-disable-next-line vue/no-v-html -- trusted message -->
        <span v-html="$t('customs.help')"></span>
      </p>
      <AppNotice tone="warning" dense>
        <!-- eslint-disable-next-line vue/no-v-html -- trusted message -->
        <span v-html="$t('customs.vat_warning')"></span>
      </AppNotice>
      <p class="admin-hint q-mb-none">
        <!-- eslint-disable-next-line vue/no-v-html -- trusted message -->
        <span v-html="$t('customs.procedure')"></span>
      </p>
    </template>
  </CrudPage>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { computed, ref } from 'vue';
import type { QTableColumn } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import CrudPage from '@/components/CrudPage.vue';
import RowLink from '@/components/table/RowLink.vue';
import {
  getPublicationReport,
  setCategoryCustomsRate,
  type CategoryPublicationRow,
  type PublicationReport,
} from '@/api/taxRates';
import { listAdminCategories, type AdminCategory } from '@/api/categories';
import { useResource } from '@/composables/useResource';

const { t } = useI18n();

const report = ref<PublicationReport | null>(null);

type CustomsRow = CategoryPublicationRow & {
  /** Rate in force when the category sets none: an ancestor's. */
  inherited_rate?: string | null;
  inherited_from?: string | null;
};

/**
 * One row per live category (tree order, full path), with the report's
 * counts; the report's « sans catégorie » row stays at the end. Every live
 * category is listed, products or not: a rate is set before the products
 * arrive.
 */
function customsRows(publication: PublicationReport, categories: AdminCategory[]): CustomsRow[] {
  const counts = new Map(
    publication.categories.filter((r) => r.category_id).map((r) => [r.category_id as string, r]),
  );
  const rows: CustomsRow[] = categories
    // A mirror holds no product and takes no customs rate.
    .filter((c) => c.is_active && !c.merged_into_id && !c.mirror_of_id)
    .map((c) => {
      const counted = counts.get(c.id);
      return {
        category_id: c.id,
        category_name: c.path.join(' › '),
        default_customs_rate_pct: c.default_customs_rate_pct,
        default_tax_rate_id: c.default_tax_rate_id,
        product_count: counted?.product_count ?? 0,
        blocked_count: counted?.blocked_count ?? 0,
        inherited_rate: c.default_customs_rate_pct ? null : c.inherited_customs_rate_pct,
        inherited_from: c.inherited_customs_rate_from,
      };
    });
  for (const row of publication.categories) {
    if (!row.category_id) rows.push(row);
  }
  return rows;
}

const resource = useResource<CustomsRow, { rate: string }>({
  list: async () => {
    const [publication, categories] = await Promise.all([
      getPublicationReport(),
      listAdminCategories(),
    ]);
    return {
      rows: customsRows(publication, categories),
      commit: () => (report.value = publication),
    };
  },
  emptyForm: () => ({ rate: '' }),
  toForm: (row) => ({ rate: row.default_customs_rate_pct ?? '' }),
  // Only a category row opens the dialog (the « no category » one has no pencil).
  save: async (form, row) => {
    if (row?.category_id) await setCategoryCustomsRate(row.category_id, form.rate.trim() || null);
  },
});
const { form, openEdit } = resource;

const columns = computed<QTableColumn[]>(() => [
  {
    name: 'category_name',
    label: t('customs.col_category'),
    field: 'category_name',
    align: 'left',
  },
  { name: 'rate', label: t('customs.col_rate'), field: 'default_customs_rate_pct', align: 'left' },
  {
    name: 'product_count',
    label: t('customs.col_products'),
    field: 'product_count',
    align: 'right',
  },
  { name: 'blocked', label: t('customs.col_hidden'), field: 'blocked_count', align: 'left' },
  { name: 'actions', label: '', field: 'category_id', align: 'right' },
]);
</script>

<style scoped lang="scss">
.customs-kpis {
  margin-bottom: 16px;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 12px;
}

.customs-kpi {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.customs-kpi__label,
.customs-kpi__hint {
  font-size: 13px;
  color: var(--n-ink-3);
}

.customs-kpi__value {
  font-size: 24px;
  font-weight: 500;
  line-height: 1.2;
}
</style>
