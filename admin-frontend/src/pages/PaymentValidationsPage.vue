<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('payments.title')" :hint="$t('payments.hint')">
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

    <HelpPanel :title="$t('help.payment_title')" :items="helpItems" steps storage-key="payment" />

    <div v-if="error || notice" class="admin-notices">
      <AppNotice v-if="error" tone="error" dense>{{ error }}</AppNotice>
      <AppNotice v-if="notice" tone="success" dense>{{ notice }}</AppNotice>
    </div>

    <div v-if="loading" class="text-center q-pa-lg">
      <q-spinner size="2em" />
    </div>

    <div v-else-if="rows.length === 0" class="app-empty">
      <q-icon name="ph:check-circle" size="28px" class="text-subtle" />
      <h3>{{ $t('payments.none') }}</h3>
      <p>
        {{ $t('payments.none_hint') }}
      </p>
    </div>

    <q-table
      v-else
      :rows="rows"
      :columns="columns"
      row-key="payment_id"
      flat
      bordered
      :rows-per-page-options="[0]"
      hide-pagination
    >
      <template #body-cell-provider="props">
        <q-td :props="props">
          <div>{{ providerLabel(props.row.provider_code) }}</div>
          <div class="text-caption text-subtle font-mono">{{ props.row.provider_code }}</div>
        </q-td>
      </template>
      <template #body-cell-amount="props">
        <q-td :props="props">
          <div class="font-mono text-weight-medium">
            {{ formatMoney(props.row.amount, props.row.currency) }}
          </div>
          <div
            v-if="(props.row.received_amount ?? 0) > 0"
            class="text-caption text-warning"
            data-testid="payment-received"
          >
            {{ $t('payments.received') }}
            <span class="font-mono">{{
              formatMoney(props.row.received_amount, props.row.currency)
            }}</span>
          </div>
        </q-td>
      </template>
      <template #body-cell-reference="props">
        <q-td :props="props" class="font-mono">{{ props.value }}</q-td>
      </template>
      <template #body-cell-user_id="props">
        <q-td :props="props">
          <div :title="props.row.user_id">
            {{ props.row.user_name || props.row.user_email || props.row.user_id.slice(0, 8) }}
          </div>
          <div v-if="props.row.user_name && props.row.user_email" class="text-caption text-subtle">
            {{ props.row.user_email }}
          </div>
        </q-td>
      </template>
      <template #body-cell-order_id="props">
        <q-td :props="props">
          <router-link
            v-if="props.row.order_id"
            :to="`/orders/${props.row.order_id}`"
            class="admin-link font-mono"
            :title="props.row.order_id"
            data-testid="payment-order"
            >{{ props.row.order_number ?? `#${props.row.order_id.slice(0, 8)}` }}</router-link
          >
          <span v-else class="text-subtle">—</span>
        </q-td>
      </template>
      <template #body-cell-actions="props">
        <q-td :props="props" align="right">
          <PaymentDecisionActions :payment="props.row" @done="onDone" />
        </q-td>
      </template>
    </q-table>
  </q-page>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import PaymentDecisionActions from '@/components/PaymentDecisionActions.vue';
import { providerLabel } from '@/utils/payments';
import { computed, onMounted, ref } from 'vue';
import type { QTableColumn } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import { formatMoney as money } from '@app/utils';
import { useShopConfigStore } from '@/stores/shopConfig';
import PageHeader from '@/components/PageHeader.vue';
import HelpPanel from '@/components/HelpPanel.vue';
import { paymentHelp } from '@/utils/helpTopics';
import { listPendingValidation, type PendingPayment } from '@/api/paymentValidations';
import { extractApiError } from '@/api/errors';

const { t } = useI18n();
// Aide partagée par les écrans de paiement, cet écran marqué.
const helpItems = computed(() => paymentHelp(t, 'validation'));

const rows = ref<PendingPayment[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);
const notice = ref<string | null>(null);

const columns = computed<QTableColumn[]>(() => [
  { name: 'provider', label: t('payments.col_type'), field: 'provider_code', align: 'left' },
  { name: 'amount', label: t('payments.col_amount'), field: 'amount', align: 'right' },
  {
    name: 'reference',
    label: t('payments.col_reference'),
    field: (r) => r.provider_reference ?? '—',
    align: 'left',
  },
  { name: 'user_id', label: t('payments.col_customer'), field: 'user_id', align: 'left' },
  { name: 'order_id', label: t('payments.col_order'), field: 'order_id', align: 'left' },
  { name: 'actions', label: '', field: 'payment_id', align: 'right' },
]);

const shopConfig = useShopConfigStore();

/** Amount in its own currency (the order's), else the reference currency. */
function formatMoney(amount: number, currency?: string | null): string {
  return Number.isFinite(amount) ? money(amount, currency || shopConfig.currency) : String(amount);
}

async function load() {
  loading.value = true;
  error.value = null;
  try {
    rows.value = await listPendingValidation();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    loading.value = false;
  }
}

async function onDone(message: string) {
  notice.value = message;
  await load();
}

onMounted(load);
</script>
