<template>
  <span class="payment-decision">
    <q-btn
      v-if="payment.is_document"
      flat
      dense
      no-caps
      icon="ph:file-text"
      :label="$t('payments.documents')"
      data-testid="payment-documents"
      @click="openAttachments"
    />
    <q-btn
      flat
      dense
      no-caps
      icon="ph:check"
      color="positive"
      :label="payment.is_document ? $t('payments.approve') : $t('payments.collect')"
      data-testid="payment-approve"
      @click="payment.is_document ? openApprove() : (receiptDialog = true)"
    />
    <!-- The API refuses to reject a manual payment with instalments in
         (payment.receipt.exists): they are cancelled first. A disabled
         button gets no events, hence the tooltip on its wrapper. -->
    <span class="payment-decision__reject">
      <q-btn
        flat
        dense
        no-caps
        icon="ph:x"
        color="negative"
        :label="$t('payments.reject')"
        :disable="rejectBlocked"
        data-testid="payment-reject"
        @click="openReject"
      />
      <q-tooltip v-if="rejectBlocked">{{ $t('payments.reject_blocked') }}</q-tooltip>
    </span>

    <!-- Encaisser un paiement manuel (en une ou plusieurs fois) -->
    <ReceiptDialog
      v-model="receiptDialog"
      :target="{ paymentId: payment.payment_id }"
      :remaining="payment.amount - (payment.received_amount ?? 0)"
      :currency="currency"
      :default-method="defaultReceiptMethod(payment.provider_code)"
      :title="$t('payments.collect_title', { provider: providerLabel(payment.provider_code) })"
      confirm-testid="payment-approve-confirm"
      @done="onReceipt"
    />

    <!-- Approuver (bon de commande) -->
    <q-dialog v-model="approveDialog">
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">{{ $t('payments.approve_title') }}</h2>
          <p class="app-dialog__text">
            {{ providerLabel(payment.provider_code) }} —
            <strong class="font-mono">{{ money(payment.amount) }}</strong>
          </p>
        </q-card-section>
        <q-card-section class="q-gutter-sm">
          <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
          <p class="admin-hint q-mb-none">{{ $t('payments.po_hint') }}</p>
          <q-input
            v-model="approveComment"
            :label="$t('payments.comment')"
            outlined
            dense
            type="textarea"
            autogrow
          />
        </q-card-section>
        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn flat no-caps :label="$t('common.cancel')" v-close-popup />
          <q-btn
            color="primary"
            unelevated
            no-caps
            :label="$t('payments.approve')"
            :loading="saving"
            data-testid="payment-approve-confirm"
            @click="submitApprove"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>

    <!-- Rejeter -->
    <q-dialog v-model="rejectDialog">
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">{{ $t('payments.reject_title') }}</h2>
          <p class="app-dialog__text">
            {{ providerLabel(payment.provider_code) }} —
            <strong class="font-mono">{{ money(payment.amount) }}</strong>
          </p>
        </q-card-section>
        <q-form @submit.prevent="submitReject">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
            <p class="admin-hint q-mb-none">{{ $t('payments.reject_hint') }}</p>
            <q-input
              v-model="rejectReason"
              :label="$t('payments.reason')"
              outlined
              dense
              type="textarea"
              autogrow
              data-testid="payment-reject-reason"
              :rules="[(v) => (!!v && v.trim().length > 0) || $t('payments.reason_rule')]"
            />
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn flat no-caps :label="$t('common.cancel')" v-close-popup />
            <q-btn
              type="submit"
              color="negative"
              unelevated
              no-caps
              :label="$t('payments.reject')"
              :loading="saving"
              data-testid="payment-reject-confirm"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>

    <!-- Pièces (bons de commande) -->
    <q-dialog v-model="attachmentsDialog">
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">{{ $t('payments.po_title') }}</h2>
        </q-card-section>
        <q-card-section>
          <AppNotice v-if="dialogError" tone="error" dense class="q-mb-sm">{{
            dialogError
          }}</AppNotice>
          <div v-if="loadingAttachments" class="text-center q-pa-md">
            <q-spinner size="1.5em" />
          </div>
          <div v-else-if="attachments.length === 0" class="text-subtle text-body2">
            {{ $t('payments.no_attachment') }}
          </div>
          <q-list v-else separator>
            <q-item v-for="att in attachments" :key="att.id">
              <q-item-section avatar><q-icon name="ph:file-text" /></q-item-section>
              <q-item-section>
                <q-item-label>{{ att.filename }}</q-item-label>
                <q-item-label caption>{{ att.mimetype }}</q-item-label>
              </q-item-section>
              <q-item-section side>
                <StatusTag
                  :label="avLabel(att)"
                  :tone="avTone(att)"
                  :icon="toneIcon(avTone(att))"
                />
              </q-item-section>
              <q-item-section side>
                <q-btn
                  :aria-label="$t('payments.download')"
                  flat
                  round
                  dense
                  icon="ph:download-simple"
                  :loading="downloadingId === att.id"
                  :disable="att.av_scanned && att.av_clean === false"
                  @click="download(att)"
                >
                  <q-tooltip>{{ $t('payments.download') }}</q-tooltip>
                </q-btn>
              </q-item-section>
            </q-item>
          </q-list>
        </q-card-section>
        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn flat no-caps :label="$t('common.close')" v-close-popup />
        </q-card-actions>
      </q-card>
    </q-dialog>
  </span>
</template>

<script setup lang="ts">
/**
 * The decision on a payment awaiting validation — approve (purchase order)
 * or collect (manual payment, in one or more instalments), and reject — with
 * its dialogs. Shared by « Validation des paiements » and the order detail,
 * so both offer the same buttons. The parent reloads on `done`, which carries
 * the success message to show.
 */
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import { toneIcon, type StatusTone } from '@app/ui/statusTone';
import { formatMoney } from '@app/utils';
import ReceiptDialog from '@/components/ReceiptDialog.vue';
import { providerLabel } from '@/utils/payments';
import { useShopConfigStore } from '@/stores/shopConfig';
import {
  approvePayment,
  getAttachmentDownloadUrl,
  listPaymentAttachments,
  rejectPayment,
  type PaymentAttachment,
  type ReceiptMethod,
  type ReceiptResult,
} from '@/api/paymentValidations';
import { extractApiError } from '@/api/errors';

export interface DecisionPayment {
  payment_id: string;
  provider_code: string | null;
  amount: number;
  currency?: string | null;
  received_amount?: number | null;
  is_document: boolean;
}

const props = defineProps<{ payment: DecisionPayment }>();
const emit = defineEmits<{ done: [message: string] }>();

const { t } = useI18n();
const shopConfig = useShopConfigStore();

/** The payment's own currency (the order's), else the reference currency. */
const currency = computed(() => props.payment.currency || shopConfig.currency);

function money(amount: number): string {
  return Number.isFinite(amount) ? formatMoney(amount, currency.value) : String(amount);
}

function defaultReceiptMethod(code: string | null): ReceiptMethod {
  if (code === 'manual_check') return 'check';
  if (code === 'manual_transfer') return 'transfer';
  return 'cash';
}

/** Instalments received on a manual payment: cancel them before rejecting. */
const rejectBlocked = computed(
  () => !props.payment.is_document && (props.payment.received_amount ?? 0) > 0,
);

const saving = ref(false);
const dialogError = ref<string | null>(null);

// --- Encaisser (paiements manuels) ---
const receiptDialog = ref(false);

function onReceipt(result: ReceiptResult) {
  emit(
    'done',
    result.payment_settled
      ? t('payments.collected')
      : t('payments.partial', { amount: money(Number(result.remaining_amount)) }),
  );
}

// --- Approuver (bon de commande) ---
const approveDialog = ref(false);
const approveComment = ref('');

function openApprove() {
  dialogError.value = null;
  approveComment.value = '';
  approveDialog.value = true;
}

async function submitApprove() {
  saving.value = true;
  dialogError.value = null;
  try {
    await approvePayment(props.payment.payment_id, {
      reference: null,
      comment: approveComment.value || null,
    });
    approveDialog.value = false;
    emit('done', t('payments.approved'));
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('payments.approve_failed');
  } finally {
    saving.value = false;
  }
}

// --- Rejeter ---
const rejectDialog = ref(false);
const rejectReason = ref('');

function openReject() {
  dialogError.value = null;
  rejectReason.value = '';
  rejectDialog.value = true;
}

async function submitReject() {
  const reason = rejectReason.value.trim();
  if (!reason) return;
  saving.value = true;
  dialogError.value = null;
  try {
    await rejectPayment(props.payment.payment_id, reason);
    rejectDialog.value = false;
    emit('done', t('payments.rejected'));
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('payments.reject_failed');
  } finally {
    saving.value = false;
  }
}

// --- Pièces (bons de commande) ---
const attachmentsDialog = ref(false);
const attachments = ref<PaymentAttachment[]>([]);
const loadingAttachments = ref(false);
const downloadingId = ref<string | null>(null);

async function openAttachments() {
  dialogError.value = null;
  attachments.value = [];
  attachmentsDialog.value = true;
  loadingAttachments.value = true;
  try {
    attachments.value = await listPaymentAttachments(props.payment.payment_id);
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('payments.docs_failed');
  } finally {
    loadingAttachments.value = false;
  }
}

async function download(att: PaymentAttachment) {
  downloadingId.value = att.id;
  dialogError.value = null;
  try {
    const url = await getAttachmentDownloadUrl(props.payment.payment_id, att.id);
    window.open(url, '_blank', 'noopener');
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('payments.download_failed');
  } finally {
    downloadingId.value = null;
  }
}

function avLabel(att: PaymentAttachment): string {
  if (!att.av_scanned) return t('payments.av_scanning');
  if (att.av_clean) return t('payments.av_clean');
  return t('payments.av_infected');
}
function avTone(att: PaymentAttachment): StatusTone {
  if (!att.av_scanned) return 'warn';
  if (att.av_clean) return 'ok';
  return 'danger';
}
</script>
