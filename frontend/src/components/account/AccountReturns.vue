<template>
  <section class="app-section">
    <div class="app-section__head">
      <h2 class="app-section__title">{{ $t('returns.title') }}</h2>
      <p class="app-section__hint">{{ $t('returns.hint') }}</p>
    </div>

    <AppNotice v-if="error" tone="error" class="q-mb-md">{{ error }}</AppNotice>

    <ul v-if="loading" class="app-rows" aria-busy="true">
      <li v-for="n in 2" :key="n" class="app-row">
        <div class="app-row__main">
          <q-skeleton type="text" width="30%" />
          <q-skeleton type="text" width="50%" />
        </div>
      </li>
    </ul>

    <div
      v-else-if="!returns.length && !error"
      class="app-empty"
      data-testid="account-returns-empty"
    >
      <q-icon name="ph:arrow-u-up-left" size="36px" class="text-subtle" />
      <h3>{{ $t('returns.none') }}</h3>
      <p>{{ $t('returns.none_text') }}</p>
      <q-btn
        outline
        color="primary"
        :label="$t('returns.to_orders')"
        :to="{ name: 'account', query: { tab: 'orders' } }"
      />
    </div>

    <ReturnRows
      v-else-if="returns.length"
      :returns="returns"
      :credit-notes="creditNotes"
      show-order
      data-testid="account-returns"
    />
  </section>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { onActivated, onMounted, ref } from 'vue';

import AppNotice from '@app/ui/AppNotice.vue';
import ReturnRows from '@/components/returns/ReturnRows.vue';
import { listMyCreditNotes, type CreditNote } from '@/api/creditNotes';
import { listMyReturns, type ReturnSummary } from '@/api/returns';
import { apiErrorMessage } from '@/utils/errors';

const { t } = useI18n();

const returns = ref<ReturnSummary[]>([]);
const creditNotes = ref<CreditNote[]>([]);
const loading = ref(true);
const error = ref<string | null>(null);

async function load() {
  error.value = null;
  try {
    returns.value = await listMyReturns();
    // The credit notes of refunded returns: a failure only hides the links.
    creditNotes.value = returns.value.some((item) => item.refund_state === 'refunded')
      ? await listMyCreditNotes().catch(() => [])
      : [];
  } catch (err) {
    error.value = apiErrorMessage(err) ?? t('returns.load_failed');
  } finally {
    loading.value = false;
  }
}

onMounted(load);
// Kept alive between tabs: a request made meanwhile shows on return.
onActivated(() => {
  if (!loading.value) void load();
});
</script>
