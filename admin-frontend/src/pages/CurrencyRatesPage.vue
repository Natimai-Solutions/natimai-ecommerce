<template>
  <CrudPage
    :title="$t('currency_rates.title')"
    :resource="resource"
    :columns="columns"
    refresh
    new-testid="currency-add"
    :new-label="$t('currency_rates.add')"
    :empty-label="$t('currency_rates.none')"
    :dialog-title="
      editing
        ? $t('currency_rates.new_rate', { code: editing.currency_code })
        : $t('currency_rates.add')
    "
  >
    <template #hint>
      <!-- eslint-disable-next-line vue/no-v-html -- trusted message -->
      <span v-html="$t('currency_rates.explain')"></span>
    </template>
    <template #intro>
      <div class="currency-display">
        <q-select
          :model-value="display.default_display_currency"
          :options="defaultOptions"
          :label="$t('currency_rates.default_display')"
          :hint="$t('currency_rates.default_display_hint', { ref: display.reference_currency })"
          outlined
          dense
          emit-value
          map-options
          :loading="savingDefault"
          class="currency-display__select"
          data-testid="currency-default-display"
          @update:model-value="saveDefault"
        />
        <p class="admin-hint currency-display__note">{{ $t('currency_rates.hidden_note') }}</p>
      </div>
    </template>

    <template #body-cell-currency_code="props">
      <q-td :props="props" class="font-mono">{{ props.row.currency_code }}</q-td>
    </template>
    <template #body-cell-rate_to_reference="props">
      <q-td :props="props" class="font-mono">{{ props.row.rate_to_reference }}</q-td>
    </template>
    <template #body-cell-source="props">
      <q-td :props="props">
        <StatusTag
          :label="props.row.source === 'manual' ? 'manuel' : 'auto'"
          :icon="props.row.source === 'manual' ? 'ph:hand' : 'ph:arrows-clockwise'"
        />
      </q-td>
    </template>
    <template #body-cell-valid_until="props">
      <q-td :props="props">
        <StatusTag
          v-if="!props.row.valid_until"
          :label="$t('currency_rates.active')"
          tone="ok"
          icon="ph:check-circle"
        />
        <span v-else>{{ props.row.valid_until }}</span>
      </q-td>
    </template>
    <template #body-cell-offered="props">
      <q-td :props="props">
        <StatusTag
          :label="
            isHidden(props.row.currency_code)
              ? $t('currency_rates.st_hidden')
              : $t('currency_rates.st_offered')
          "
          :tone="isHidden(props.row.currency_code) ? 'neutral' : 'ok'"
          :icon="isHidden(props.row.currency_code) ? 'ph:eye-slash' : 'ph:eye'"
          :data-testid="`currency-offered-${props.row.currency_code}`"
        />
      </q-td>
    </template>
    <!-- A rate is never edited: « Update » records a new rate for the currency. -->
    <template #body-cell-actions="props">
      <q-td :props="props" align="right" class="currency-actions">
        <q-btn
          v-if="!props.row.valid_until"
          flat
          dense
          no-caps
          :icon="isHidden(props.row.currency_code) ? 'ph:eye' : 'ph:eye-slash'"
          :label="
            isHidden(props.row.currency_code)
              ? $t('currency_rates.offer')
              : $t('currency_rates.hide')
          "
          :loading="togglingCode === props.row.currency_code"
          :data-testid="`currency-toggle-${props.row.currency_code}`"
          @click="toggleDisplay(props.row.currency_code)"
        />
        <q-btn
          flat
          dense
          no-caps
          icon="ph:pencil-simple"
          :label="$t('currency_rates.update')"
          @click="openEdit(props.row)"
        />
      </q-td>
    </template>

    <template #form>
      <q-input
        v-if="!editing"
        v-model="form.currency_code"
        :label="$t('currency_rates.code')"
        :hint="$t('currency_rates.code_hint')"
        outlined
        dense
        maxlength="3"
        class="font-mono"
        data-testid="currency-code"
        :rules="[(v: string) => /^[A-Za-z]{3}$/.test(v) || $t('currency_rates.code_rule')]"
        @update:model-value="(v) => (form.currency_code = String(v ?? '').toUpperCase())"
      />
      <q-input
        v-model="form.rate_to_reference"
        :label="$t('currency_rates.rate')"
        type="number"
        step="0.000001"
        outlined
        dense
        :rules="req"
      />
      <q-input
        v-model="form.valid_from"
        :label="$t('currency_rates.valid_from')"
        type="date"
        outlined
        dense
        :rules="req"
      />
    </template>
  </CrudPage>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { computed, ref } from 'vue';
import type { QTableColumn } from 'quasar';
import StatusTag from '@app/ui/StatusTag.vue';
import { todayLocal } from '@app/utils';
import CrudPage from '@/components/CrudPage.vue';
import {
  listCurrencyRates,
  setCurrencyDisplay,
  setDefaultDisplayCurrency,
  upsertCurrencyRate,
  type CurrencyDisplaySettings,
  type CurrencyRate,
} from '@/api/currencyRates';
import { extractApiError } from '@/api/errors';
import { useResource } from '@/composables/useResource';

const { t } = useI18n();

// --- Display currencies (R9 / T2): offered to the visitor, default ---
const display = ref<CurrencyDisplaySettings>({
  reference_currency: '',
  default_display_currency: '',
  hidden_display_currencies: [],
});
const savingDefault = ref(false);
const togglingCode = ref<string | null>(null);

function isHidden(code: string): boolean {
  return display.value.hidden_display_currencies.includes(code.toUpperCase());
}

interface RateForm {
  currency_code: string;
  rate_to_reference: string;
  valid_from: string;
}

const resource = useResource<CurrencyRate, RateForm>({
  list: async () => {
    const response = await listCurrencyRates();
    return {
      rows: response.data,
      commit: () => {
        display.value = {
          reference_currency: response.reference_currency,
          default_display_currency: response.default_display_currency,
          hidden_display_currencies: response.hidden_display_currencies,
        };
      },
    };
  },
  // A new currency is a first rate on a new code (offered to the visitor at once).
  emptyForm: () => ({ currency_code: '', rate_to_reference: '', valid_from: todayLocal() }),
  toForm: (rate) => ({
    currency_code: rate.currency_code,
    rate_to_reference: rate.rate_to_reference,
    valid_from: todayLocal(),
  }),
  save: async (form, rate) => {
    const code = (rate?.currency_code ?? form.currency_code).trim().toUpperCase();
    await upsertCurrencyRate(code, {
      rate_to_reference: form.rate_to_reference,
      valid_from: form.valid_from,
    });
    notice.value = rate
      ? t('currency_rates.rate_saved', { code })
      : t('currency_rates.added', { code });
  },
  messages: { saveFailed: 'common.update_failed' },
});
const { error, notice, form, openEdit } = resource;
const editing = resource.editing;

/** The reference currency, then every offered currency with an open rate. */
const defaultOptions = computed(() => {
  const codes = new Set<string>([display.value.reference_currency]);
  for (const r of resource.rows.value) {
    if (!r.valid_until && !isHidden(r.currency_code)) codes.add(r.currency_code);
  }
  return [...codes].filter(Boolean).map((code) => ({ value: code, label: code }));
});

async function saveDefault(code: string) {
  if (!code || code === display.value.default_display_currency) return;
  savingDefault.value = true;
  error.value = null;
  notice.value = null;
  try {
    display.value = await setDefaultDisplayCurrency(code);
    notice.value = t('currency_rates.default_saved', { code });
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    savingDefault.value = false;
  }
}

async function toggleDisplay(code: string) {
  togglingCode.value = code;
  error.value = null;
  notice.value = null;
  try {
    const hidden = isHidden(code);
    display.value = await setCurrencyDisplay(code, hidden);
    notice.value = t(hidden ? 'currency_rates.offered_done' : 'currency_rates.hidden_done', {
      code,
    });
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.update_failed');
  } finally {
    togglingCode.value = null;
  }
}

const req = [
  (v: string | number | null | undefined) =>
    (v !== null && v !== undefined && String(v).length > 0) || t('common.required'),
];

const columns = computed<QTableColumn[]>(() => [
  {
    name: 'currency_code',
    label: t('currency_rates.col_currency'),
    field: 'currency_code',
    align: 'left',
  },
  {
    name: 'rate_to_reference',
    label: t('currency_rates.col_rate'),
    field: 'rate_to_reference',
    align: 'left',
  },
  { name: 'valid_from', label: t('currency_rates.col_from'), field: 'valid_from', align: 'left' },
  {
    name: 'valid_until',
    label: t('currency_rates.col_until'),
    field: 'valid_until',
    align: 'left',
  },
  { name: 'source', label: t('currency_rates.col_source'), field: 'source', align: 'left' },
  {
    name: 'offered',
    label: t('currency_rates.col_offered'),
    field: 'currency_code',
    align: 'left',
  },
  { name: 'actions', label: '', field: 'id', align: 'right' },
]);
</script>

<style scoped lang="scss">
.currency-display {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 8px 24px;
  margin-bottom: 16px;
}

.currency-display__select {
  min-width: 260px;
}

.currency-display__note {
  flex: 1 1 320px;
  margin: 0;
}

.currency-actions {
  white-space: nowrap;
}
</style>
