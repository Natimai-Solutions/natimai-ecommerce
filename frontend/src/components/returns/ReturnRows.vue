<template>
  <ul class="app-rows">
    <li
      v-for="item in returns"
      :key="item.id"
      class="app-row"
      :data-testid="`return-row-${item.number}`"
    >
      <q-icon name="ph:arrow-u-up-left" size="20px" class="text-subtle" />
      <div class="app-row__main">
        <span class="app-row__title font-mono">{{ item.number }}</span>
        <span class="app-row__meta">
          {{ $t(returnReasonKey(item.reason)) }} ·
          {{ $t('returns.units', { n: item.units }, item.units) }} ·
          {{ $t('returns.requested_on', { date: formatDate(item.requested_at) }) }}
        </span>
        <router-link
          v-if="showOrder"
          :to="{ name: 'order-tracking', params: { id: item.order_id } }"
          class="app-row__meta text-link"
        >
          {{ $t('returns.order_ref', { ref: orderRef(item.order_number, item.order_id) }) }}
        </router-link>
        <div
          v-if="item.status === 'accepted'"
          class="return-row__next"
          :data-testid="`return-next-${item.number}`"
        >
          <p class="return-row__lead">
            {{ $t('returns.accepted_text', { number: item.number }) }}
          </p>
          <template v-if="item.return_address">
            <span class="return-row__label">{{ $t('returns.return_address') }}</span>
            <p class="return-row__text">{{ item.return_address }}</p>
          </template>
          <template v-if="item.return_instructions">
            <span class="return-row__label">{{ $t('returns.return_instructions') }}</span>
            <p class="return-row__text">{{ item.return_instructions }}</p>
          </template>
          <template v-if="item.decision_message">
            <span class="return-row__label">{{ $t('returns.team_message') }}</span>
            <p class="return-row__text">{{ item.decision_message }}</p>
          </template>
          <p class="app-row__meta">
            {{
              $t(
                item.return_shipping_paid_by === 'customer'
                  ? 'returns.shipping_customer'
                  : 'returns.shipping_shop',
              )
            }}
          </p>
        </div>
        <div
          v-else-if="item.status === 'rejected' && item.rejection_reason"
          class="return-row__next"
          :data-testid="`return-reason-${item.number}`"
        >
          <span class="return-row__label">{{ $t('returns.rejection_reason') }}</span>
          <p class="return-row__text">{{ item.rejection_reason }}</p>
        </div>
        <p v-else-if="item.status === 'received'" class="app-row__meta">
          {{ $t('returns.received_text') }}
        </p>
        <div v-else-if="item.status === 'closed' && item.closing_note" class="return-row__next">
          <span class="return-row__label">{{ $t('returns.closing_note') }}</span>
          <p class="return-row__text">{{ item.closing_note }}</p>
        </div>
        <div
          v-if="refundStateKey(item.refund_state)"
          class="return-row__next"
          :data-testid="`return-refund-${item.number}`"
        >
          <p class="return-row__lead">
            {{
              $t(refundStateKey(item.refund_state) ?? '', {
                amount: money(item.refund_amount, item.currency),
                date: item.refunded_at ? formatDate(item.refunded_at) : '',
              })
            }}
          </p>
          <template v-if="Number(item.deduction_amount ?? 0) > 0">
            <span class="return-row__label">
              {{
                $t('returns.refund_deduction', {
                  amount: money(item.deduction_amount, item.currency),
                })
              }}
            </span>
            <p v-if="item.deduction_reason" class="return-row__text">
              {{ item.deduction_reason }}
            </p>
          </template>
          <span
            v-if="Number(item.return_shipping_amount ?? 0) > 0"
            class="return-row__label"
            :data-testid="`return-postage-${item.number}`"
          >
            {{
              $t('returns.refund_postage', {
                amount: money(item.return_shipping_amount, item.currency),
              })
            }}
          </span>
          <div v-if="noteOf(item.number)">
            <q-btn
              flat
              dense
              no-caps
              color="primary"
              icon="ph:file-pdf"
              :label="
                $t('returns.credit_note_download', {
                  number: noteOf(item.number)?.credit_note_number ?? '',
                })
              "
              :loading="downloading === item.number"
              :data-testid="`return-credit-note-${item.number}`"
              @click="download(item.number)"
            />
          </div>
          <p v-if="downloadError === item.number" class="return-row__error" role="alert">
            {{ $t('returns.credit_note_failed') }}
          </p>
        </div>
      </div>
      <StatusTag
        :tone="returnStatusTone(item.status)"
        :label="$t(returnStatusKey(item.status))"
        :data-testid="`return-status-${item.number}`"
      />
    </li>
  </ul>
</template>

<script setup lang="ts">
import { ref } from 'vue';
import { formatDate, orderRef } from '@app/utils';

import StatusTag from '@app/ui/StatusTag.vue';
import { downloadCreditNotePdf, type CreditNote } from '@/api/creditNotes';
import type { ReturnSummary } from '@/api/returns';
import { useCurrencyStore } from '@/stores/currency';
import { orderMoney } from '@/utils/money';
import {
  creditNoteForReturn,
  refundStateKey,
  returnReasonKey,
  returnStatusKey,
  returnStatusTone,
} from '@/utils/returns';

/**
 * Return requests with their reason, units and status; once the team
 * decided, what to do next (address and instructions of an accepted return,
 * the reason of a refusal, the note of a closed return); once refunded, the
 * amount and the credit note (`creditNotes`: the customer's, matched by the
 * return's number).
 */
const props = defineProps<{
  returns: ReturnSummary[];
  showOrder?: boolean;
  creditNotes?: CreditNote[];
}>();

const currencyStore = useCurrencyStore();
const downloading = ref<string | null>(null);
const downloadError = ref<string | null>(null);

function money(amount: string | null | undefined, currency: string | null | undefined): string {
  return orderMoney(amount ?? '0', currency, currencyStore.reference);
}

function noteOf(returnNumber: string): CreditNote | null {
  return creditNoteForReturn(props.creditNotes ?? [], returnNumber);
}

async function download(returnNumber: string) {
  const note = noteOf(returnNumber);
  if (!note) return;
  downloading.value = returnNumber;
  downloadError.value = null;
  try {
    await downloadCreditNotePdf(note);
  } catch {
    downloadError.value = returnNumber;
  } finally {
    downloading.value = null;
  }
}
</script>

<style scoped lang="scss">
.return-row__next {
  margin-top: 6px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.return-row__lead {
  margin: 0 0 4px;
  font-size: 14px;
  color: var(--n-ink-2);
}

.return-row__label {
  font-size: 12px;
  font-weight: 500;
  color: var(--n-ink-3);
}

.return-row__error {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--n-danger);
}

.return-row__text {
  margin: 0 0 6px;
  font-size: 14px;
  color: var(--n-ink);
  white-space: pre-line;
}
</style>
