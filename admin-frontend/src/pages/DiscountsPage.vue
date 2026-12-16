<template>
  <CrudPage
    :title="$t('discounts.title')"
    :hint="$t('discounts.intro')"
    :resource="resource"
    :columns="columns"
    refresh
    :new-label="$t('discounts.new')"
    :empty-label="$t('discounts.none')"
    :dialog-title="
      editing
        ? $t('discounts.edit_title', { name: editing.code ?? editing.name })
        : $t('discounts.new_title')
    "
    :save-label="editing ? $t('discounts.save') : $t('discounts.create')"
  >
    <template #intro>
      <HelpPanel :title="$t('help.pricing_title')" :items="helpItems" steps storage-key="pricing" />
    </template>

    <template #body-cell-code="props">
      <q-td :props="props">
        <span :class="{ 'font-mono': props.row.code }">
          <RowLink :title="props.row.name" @open="openEdit(props.row)">{{
            props.row.code ?? props.row.name
          }}</RowLink>
        </span>
        <div v-if="props.row.code" class="text-caption text-muted">{{ props.row.name }}</div>
      </q-td>
    </template>
    <template #body-cell-value="props">
      <q-td :props="props">{{ valueLabel(props.row) }}</q-td>
    </template>
    <template #body-cell-uses="props">
      <q-td :props="props" align="center">
        <span class="font-mono"
          >{{ props.row.current_uses
          }}<span v-if="props.row.max_uses"> / {{ props.row.max_uses }}</span></span
        >
        <div v-if="props.row.max_uses_per_customer" class="text-caption text-muted">
          {{ $t('discounts.per_customer', { n: props.row.max_uses_per_customer }) }}
        </div>
      </q-td>
    </template>
    <template #body-cell-state="props">
      <q-td :props="props" align="center">
        <StatusTag
          :label="stateOf(props.row).label"
          :tone="stateOf(props.row).tone"
          :icon="toneIcon(stateOf(props.row).tone)"
        />
      </q-td>
    </template>
    <template #row-actions="{ row }">
      <q-toggle
        :model-value="row.is_active"
        dense
        color="positive"
        :disable="togglingId === row.id"
        @update:model-value="(val) => toggleActive(row, val)"
      >
        <q-tooltip>{{ $t('discounts.active') }}</q-tooltip>
      </q-toggle>
    </template>

    <template #form>
      <q-input v-model="form.name" :label="$t('discounts.name')" outlined dense :rules="req" />
      <q-input
        v-model="form.code"
        :label="$t('discounts.code')"
        :hint="$t('discounts.code_hint')"
        outlined
        dense
        :rules="req"
      />
      <div class="row q-col-gutter-sm">
        <q-input
          v-model="form.percentage"
          :label="$t('discounts.percent')"
          type="number"
          step="0.01"
          min="0.01"
          max="100"
          outlined
          dense
          class="col-6"
          :disable="!!form.amount"
        />
        <q-input
          v-model="form.amount"
          :label="$t('discounts.amount', { currency })"
          type="number"
          step="1"
          min="1"
          outlined
          dense
          class="col-6"
          :disable="!!form.percentage"
        />
      </div>
      <q-select
        v-model="form.target"
        :options="targetOptions"
        :label="$t('discounts.applies')"
        outlined
        dense
        emit-value
        map-options
      />
      <q-input
        v-if="form.target === 'product'"
        v-model="form.product_id"
        :label="$t('discounts.product_id')"
        outlined
        dense
        :rules="req"
      />
      <q-select
        v-if="form.target === 'category'"
        v-model="form.category_id"
        :options="categoryOptions"
        :label="$t('discounts.category')"
        outlined
        dense
        emit-value
        map-options
        :rules="req"
      />
      <q-input
        v-model="form.min_order_amount"
        :label="$t('discounts.minimum', { currency })"
        type="number"
        min="0"
        outlined
        dense
      />
      <div class="row q-col-gutter-sm">
        <q-input
          v-model.number="form.max_uses"
          :label="$t('discounts.max_uses')"
          type="number"
          min="1"
          outlined
          dense
          class="col-6"
        />
        <q-input
          v-model.number="form.max_uses_per_customer"
          :label="$t('discounts.max_per_customer')"
          type="number"
          min="1"
          outlined
          dense
          class="col-6"
        />
      </div>
      <div class="row q-col-gutter-sm">
        <q-input
          v-model="form.start_date"
          :label="$t('discounts.valid_from')"
          type="date"
          outlined
          dense
          class="col-6"
        />
        <q-input v-model="form.end_date" label="au" type="date" outlined dense class="col-6" />
      </div>
      <q-toggle
        v-model="form.applies_to_promoted"
        :label="$t('discounts.promoted')"
        data-testid="coupon-applies-to-promoted"
      />
      <div class="text-caption text-muted">
        {{ $t('discounts.promoted_off') }}
      </div>
      <q-input v-model="form.description" :label="$t('discounts.internal')" outlined dense />
    </template>
  </CrudPage>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { formatDate, formatMoney, formatPercent } from '@app/utils';
import { computed, onMounted, ref } from 'vue';
import type { QTableColumn } from 'quasar';
import StatusTag from '@app/ui/StatusTag.vue';
import { toneIcon, type StatusTone } from '@app/ui/statusTone';
import CrudPage from '@/components/CrudPage.vue';
import RowLink from '@/components/table/RowLink.vue';
import HelpPanel from '@/components/HelpPanel.vue';
import { pricingHelp } from '@/utils/helpTopics';
import {
  DISCOUNT_TARGET_LABELS,
  createDiscount,
  listDiscounts,
  updateDiscount,
  type Discount,
  type DiscountCreate,
  type DiscountTarget,
} from '@/api/discounts';
import { categoryPathOptions, listCategories, type Category } from '@/api/categories';
import { useResource } from '@/composables/useResource';
import { useShopConfigStore } from '@/stores/shopConfig';

const { t } = useI18n();
// Aide partagée par les quatre écrans de prix, cet écran marqué.
const helpItems = computed(() => pricingHelp(t, 'coupon'));

const shopConfig = useShopConfigStore();
const currency = computed(() => shopConfig.currency);
const togglingId = ref<string | null>(null);

const req = [
  (v: string | number | null | undefined) =>
    (v !== null && v !== undefined && String(v).trim().length > 0) || t('common.required'),
];

const targetOptions = (Object.keys(DISCOUNT_TARGET_LABELS) as DiscountTarget[]).map((value) => ({
  value,
  label: DISCOUNT_TARGET_LABELS[value],
}));
const categoryOptions = ref<{ label: string; value: string }[]>([]);

function valueLabel(d: Discount): string {
  const base = d.percentage
    ? `-${formatPercent(d.percentage)}`
    : d.amount
      ? `-${formatMoney(d.amount)}`
      : '—';
  const scope = DISCOUNT_TARGET_LABELS[d.target] ?? d.target;
  const min = d.min_order_amount
    ? t('discounts.from_amount', {
        amount: formatMoney(d.min_order_amount),
      })
    : '';
  const stack = d.applies_to_promoted === false ? t('discounts.not_promoted') : '';
  return `${base} · ${scope}${min}${stack}`;
}

function stateOf(d: Discount): { label: string; tone: StatusTone } {
  if (!d.is_active) return { label: t('discounts.st_disabled'), tone: 'neutral' };
  const now = Date.now();
  if (d.start_date && new Date(d.start_date).getTime() > now)
    return { label: t('discounts.st_upcoming'), tone: 'neutral' };
  if (d.end_date && new Date(d.end_date).getTime() < now)
    return { label: t('discounts.st_expired'), tone: 'warn' };
  if (d.max_uses !== null && d.current_uses >= d.max_uses)
    return { label: t('discounts.st_exhausted'), tone: 'warn' };
  return { label: t('discounts.st_active'), tone: 'ok' };
}

const columns = computed<QTableColumn<Discount>[]>(() => [
  { name: 'code', label: t('discounts.col_code'), field: 'code', align: 'left', sortable: true },
  { name: 'value', label: t('discounts.col_discount'), field: 'percentage', align: 'left' },
  { name: 'uses', label: t('discounts.col_uses'), field: 'current_uses', align: 'center' },
  {
    name: 'validity',
    label: t('discounts.col_validity'),
    field: (row) =>
      `${formatDate(row.start_date, { empty: '∞' })} → ${formatDate(row.end_date, { empty: '∞' })}`,
    align: 'left',
  },
  { name: 'state', label: t('discounts.col_state'), field: 'is_active', align: 'center' },
  { name: 'actions', label: '', field: 'id', align: 'right' },
]);

async function loadCategories() {
  try {
    const categories: Category[] = await listCategories();
    // Full paths, mirrors left out (a discount targets the main category).
    categoryOptions.value = categoryPathOptions(categories);
  } catch {
    // The selector stays empty; the target can still be set by product or order.
  }
}

// --- Create / edit --------------------------------------------------------
interface DiscountForm {
  name: string;
  code: string;
  percentage: string;
  amount: string;
  target: DiscountTarget;
  product_id: string;
  category_id: string;
  min_order_amount: string;
  max_uses: number | null;
  max_uses_per_customer: number | null;
  start_date: string;
  end_date: string;
  description: string;
  applies_to_promoted: boolean;
}

function toForm(source?: Discount): DiscountForm {
  return {
    name: source?.name ?? '',
    code: source?.code ?? '',
    percentage: source?.percentage ? String(Number(source.percentage)) : '',
    amount: source?.amount ? String(Number(source.amount)) : '',
    target: source?.target ?? 'order',
    product_id: source?.product_id ?? '',
    category_id: source?.category_id ?? '',
    min_order_amount: source?.min_order_amount ? String(Number(source.min_order_amount)) : '',
    max_uses: source?.max_uses ?? null,
    max_uses_per_customer: source?.max_uses_per_customer ?? null,
    start_date: source?.start_date ? source.start_date.slice(0, 10) : '',
    end_date: source?.end_date ? source.end_date.slice(0, 10) : '',
    description: source?.description ?? '',
    applies_to_promoted: source?.applies_to_promoted ?? true,
  };
}

function buildPayload(form: DiscountForm): DiscountCreate {
  return {
    name: form.name.trim(),
    description: form.description.trim() || null,
    discount_type: 'coupon',
    code: form.code.trim().toUpperCase(),
    percentage: form.percentage ? form.percentage : null,
    amount: form.amount ? form.amount : null,
    min_order_amount: form.min_order_amount ? form.min_order_amount : null,
    max_uses: form.max_uses || null,
    max_uses_per_customer: form.max_uses_per_customer || null,
    target: form.target,
    product_id: form.target === 'product' ? form.product_id.trim() || null : null,
    category_id: form.target === 'category' ? form.category_id || null : null,
    start_date: form.start_date ? `${form.start_date}T00:00:00` : null,
    end_date: form.end_date ? `${form.end_date}T23:59:59` : null,
    applies_to_promoted: form.applies_to_promoted,
  };
}

const resource = useResource<Discount, DiscountForm>({
  list: async () => (await listDiscounts()).filter((d) => d.discount_type === 'coupon'),
  emptyForm: () => toForm(),
  toForm,
  validate: (form) => (!form.percentage && !form.amount ? t('discounts.err_value') : null),
  save: (form, discount) => {
    const payload = buildPayload(form);
    return discount ? updateDiscount(discount.id, payload) : createDiscount(payload);
  },
});
const { form, openEdit } = resource;
const editing = resource.editing;

async function toggleActive(discount: Discount, value: boolean) {
  togglingId.value = discount.id;
  await resource.run(
    async () => {
      await updateDiscount(discount.id, { is_active: value });
      discount.is_active = value;
    },
    { failed: 'common.update_failed', reload: false },
  );
  togglingId.value = null;
}

onMounted(() => {
  void shopConfig.load();
  void loadCategories();
});
</script>
