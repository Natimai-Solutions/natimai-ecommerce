<template>
  <q-page class="order page-container app-page">
    <router-link
      v-if="!linkToken"
      :to="{ name: 'account', query: { tab: 'orders' } }"
      class="order__back"
    >
      <q-icon name="ph:arrow-left" size="16px" /> {{ $t('tracking.my_orders') }}
    </router-link>

    <div v-if="loading" aria-busy="true" class="order__loading">
      <q-skeleton type="text" width="240px" height="44px" />
      <q-skeleton type="text" width="180px" />
    </div>

    <AppNotice v-else-if="errorMessage" tone="error">
      {{ errorMessage }}
      <template v-if="!linkToken" #action>
        <q-btn
          flat
          :label="$t('tracking.my_orders_btn')"
          :to="{ name: 'account', query: { tab: 'orders' } }"
        />
      </template>
    </AppNotice>

    <template v-else-if="tracking">
      <header class="order__head">
        <h1 class="page-title font-mono order__ref">{{ reference }}</h1>
        <p v-if="order?.created_at" class="order__date">
          {{ $t('tracking.placed_on', { date: formatDate(order.created_at) }) }}
        </p>
        <div class="order__tags">
          <StatusTag
            v-if="order"
            :tone="paymentFacet(order.order_status_name).tone"
            :icon="paymentFacet(order.order_status_name).icon"
            :label="paymentFacet(order.order_status_name).label"
          />
          <StatusTag
            v-if="order && deliveryFacet(order.order_status_name)"
            :tone="deliveryFacet(order.order_status_name)!.tone"
            :icon="deliveryFacet(order.order_status_name)!.icon"
            :label="deliveryFacet(order.order_status_name)!.label"
          />
          <StatusTag
            v-else-if="order?.order_status_name !== 'Cancelled'"
            :tone="shippingTone(tracking.overall_status)"
            icon="ph:truck"
            :label="shippingLabel(tracking.overall_status)"
          />
        </div>
      </header>

      <AppNotice
        v-if="linkToken"
        tone="info"
        icon="ph:link"
        class="order__notice"
        data-testid="tracking-link-notice"
      >
        {{ $t('tracking.link_notice') }}
      </AppNotice>

      <AppNotice
        v-for="scenario in tracking.exception_scenarios"
        :key="scenario"
        dense
        tone="warning"
        class="order__notice"
      >
        {{ scenarioLabel(scenario) }}
      </AppNotice>

      <div class="order__layout">
        <div class="order__main">
          <section v-if="departure" class="app-section" data-testid="order-departure">
            <div class="app-panel departure">
              <q-icon name="ph:calendar-check" size="22px" class="departure__icon" />
              <div>
                <p class="departure__title">
                  {{ $t('tracking.departure', { name: departure.name }) }}
                  <StatusTag tone="neutral" :label="statusLabel(departure.status)" />
                </p>
                <p class="departure__text">
                  {{ $t('tracking.cutoff', { date: formatDate(departure.order_cutoff_at) }) }}
                  <template v-if="departure.estimated_delivery_at">
                    {{ $t('tracking.eta', { date: formatDate(departure.estimated_delivery_at) }) }}
                  </template>
                </p>
              </div>
            </div>
          </section>

          <section v-if="lines.length" class="app-section" data-testid="order-lines">
            <div class="app-section__head">
              <h2 class="app-section__title">{{ $t('tracking.items') }}</h2>
            </div>
            <ul class="app-rows">
              <li v-for="line in lines" :key="line.order_line_id" class="app-row line">
                <component
                  :is="line.product_available ? 'router-link' : 'div'"
                  :to="
                    line.product_available
                      ? { name: 'product-detail', params: { id: line.product_id } }
                      : undefined
                  "
                  class="line__media"
                  tabindex="-1"
                  aria-hidden="true"
                >
                  <ProductImage :src="line.image_url" alt="" glyph-size="24px" />
                </component>
                <div class="app-row__main">
                  <span v-if="line.manufacturer" class="line__brand">{{ line.manufacturer }}</span>
                  <router-link
                    v-if="line.product_available"
                    :to="{ name: 'product-detail', params: { id: line.product_id } }"
                    class="app-row__title"
                  >
                    {{ line.product_name }}
                  </router-link>
                  <span v-else class="app-row__title">{{ line.product_name }}</span>
                  <span class="app-row__meta font-mono">
                    {{ line.quantity }} × {{ money(line.unit_price) }}
                  </span>
                  <span v-if="line.import_mode_label" class="app-row__meta">
                    {{ $t('tracking.import_mode', { mode: line.import_mode_label }) }}
                  </span>
                  <span v-if="line.serial_numbers.length" class="app-row__meta">
                    {{ $t('tracking.serials') }}
                    <span class="font-mono">{{ line.serial_numbers.join(', ') }}</span>
                  </span>
                  <span v-if="line.warranty_until" class="app-row__meta">
                    {{
                      $t('tracking.warranty_until', {
                        n: line.warranty_months,
                        date: formatDate(line.warranty_until),
                      })
                    }}
                  </span>
                  <span v-else-if="line.warranty_months" class="app-row__meta">
                    {{ $t('tracking.warranty_from', { n: line.warranty_months }) }}
                  </span>
                </div>
                <span class="font-mono line__total">
                  {{ money(String(Number(line.unit_price) * line.quantity)) }}
                </span>
              </li>
            </ul>
          </section>

          <section v-if="orderReturns.length" class="app-section" data-testid="order-returns">
            <div class="app-section__head">
              <h2 class="app-section__title">{{ $t('returns.order_returns') }}</h2>
            </div>
            <ReturnRows :returns="orderReturns" :credit-notes="orderCreditNotes" />
          </section>

          <section class="app-section">
            <div class="app-section__head">
              <h2 class="app-section__title">{{ $t('tracking.routing') }}</h2>
              <span v-if="tracking.trackings.length" class="app-section__hint">
                {{ shippingLabel(tracking.overall_status) }}
              </span>
            </div>

            <div v-if="tracking.trackings.length === 0" class="app-empty legs__empty">
              <q-icon name="ph:package" size="32px" class="text-subtle" />
              <p>{{ $t('tracking.no_legs') }}</p>
            </div>

            <ol v-else class="legs">
              <li
                v-for="segment in sortedSegments"
                :key="segment.id"
                class="leg"
                :class="{
                  'leg--current': segment.sequence_order === tracking.current_route_sequence,
                }"
              >
                <span class="leg__dot" aria-hidden="true" />
                <div class="leg__body">
                  <span class="leg__title">{{
                    legLabel(segment) ?? $t('tracking.step_n', { n: segment.sequence_order })
                  }}</span>
                  <span v-if="segment.carrier_name || segment.tracking_ref" class="leg__meta">
                    {{ segment.carrier_name }}
                    <span v-if="segment.tracking_ref" class="font-mono">
                      {{ segment.carrier_name ? '·' : '' }} {{ segment.tracking_ref }}
                    </span>
                    <a
                      v-if="segment.tracking_url"
                      :href="segment.tracking_url"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="text-link leg__link"
                    >
                      {{ $t('tracking.track_parcel') }}
                      <q-icon name="ph:arrow-square-out" size="14px" />
                    </a>
                  </span>
                  <span v-if="segment.estimated_delivery" class="leg__meta">
                    {{ $t('tracking.leg_eta', { date: formatDate(segment.estimated_delivery) }) }}
                  </span>
                  <span v-if="segment.consolidation_id" class="leg__meta">
                    {{ $t('tracking.consolidated') }}
                  </span>
                  <span v-if="customerNote(segment.notes)" class="leg__meta">
                    {{ customerNote(segment.notes) }}
                  </span>
                  <span v-if="segment.last_status_update" class="leg__time">
                    {{
                      $t('tracking.updated', { date: formatDateTime(segment.last_status_update) })
                    }}
                  </span>
                </div>
              </li>
            </ol>

            <ul v-if="tracking.consolidations.length" class="app-rows consolidations">
              <li v-for="c in tracking.consolidations" :key="c.id" class="app-row">
                <q-icon name="ph:stack" size="20px" class="text-subtle" />
                <div class="app-row__main">
                  <span class="app-row__title">{{ c.name }}</span>
                  <span class="app-row__meta font-mono">{{ c.consolidation_code }}</span>
                </div>
              </li>
            </ul>
          </section>
        </div>

        <aside v-if="order" class="order__aside" :aria-label="$t('tracking.summary')">
          <div class="app-panel summary">
            <h2 class="summary__title">{{ $t('tracking.summary_title') }}</h2>
            <div class="app-kv">
              <span>{{ $t('tracking.subtotal') }}</span>
              <span class="font-mono">{{ money(order.subtotal_amount) }}</span>
            </div>
            <div class="app-kv">
              <span>{{ deliveryLabel ?? $t('tracking.delivery') }}</span>
              <span class="font-mono">{{ money(order.shipping_fee_amount) }}</span>
            </div>
            <div v-if="isPositiveAmount(order.payment_fee_amount)" class="app-kv">
              <span>{{ $t('tracking.payment_fee') }}</span>
              <span class="font-mono">{{ money(order.payment_fee_amount) }}</span>
            </div>
            <div
              v-if="order.discount_code && isPositiveAmount(codeDiscountAmount)"
              class="app-kv app-kv--credit"
            >
              <span>{{ $t('tracking.discount', { code: order.discount_code }) }}</span>
              <span class="font-mono">−{{ money(codeDiscountAmount) }}</span>
            </div>
            <div
              v-if="isPositiveAmount(order.pack_discount_amount)"
              class="app-kv app-kv--credit"
              data-testid="tracking-pack-discount"
            >
              <span
                >{{ $t('tracking.pack_discount') }}
                <small v-if="order.pack_discounts?.length">{{
                  order.pack_discounts.map((p) => p.name).join(', ')
                }}</small></span
              >
              <span class="font-mono">−{{ money(order.pack_discount_amount ?? '0') }}</span>
            </div>
            <div class="app-kv app-kv--total">
              <span>{{ $t('tracking.total') }}</span>
              <span class="font-mono">{{ money(order.total_amount) }}</span>
            </div>

            <!-- An order still unpaid (card refused, PayPal abandoned…): the
                 only way back to a payment. -->
            <div v-if="firstPaymentDue" class="summary__block" data-testid="order-unpaid">
              <p class="summary__note">{{ $t('tracking.unpaid_text') }}</p>
              <q-btn
                v-if="!linkToken"
                unelevated
                color="primary"
                :label="$t('tracking.pay_now', { amount: money(firstPaymentDue) })"
                class="summary__cta"
                :to="{ name: 'order-balance', params: { id: order.id } }"
                data-testid="order-pay-now"
              />
              <p v-else class="summary__note">{{ $t('tracking.balance_login') }}</p>
            </div>

            <div v-if="partialPayment" class="summary__block" data-testid="order-partial">
              <div class="app-kv app-kv--credit">
                <span>{{ $t('tracking.paid') }}</span>
                <span class="font-mono">{{ money(partialPayment.paid) }}</span>
              </div>
              <div class="app-kv">
                <span>{{ $t('tracking.due') }}</span>
                <span class="font-mono">{{ money(partialPayment.due) }}</span>
              </div>
              <p class="summary__note">
                {{ $t('tracking.partial_note') }}
              </p>
            </div>

            <div
              v-if="order.payment_plan === 'deposit'"
              class="summary__block"
              data-testid="order-deposit"
            >
              <div class="app-kv">
                <span>{{ $t('tracking.deposit_paid') }}</span>
                <span class="font-mono">{{ money(order.deposit_amount) }}</span>
              </div>
              <div class="app-kv">
                <span>
                  {{ $t('tracking.balance') }}
                  <StatusTag
                    v-if="order.balance_paid_at"
                    tone="ok"
                    :label="$t('tracking.balance_paid')"
                  />
                  <StatusTag
                    v-else-if="order.balance_due"
                    tone="warn"
                    :label="$t('tracking.balance_due_tag')"
                  />
                </span>
                <span class="font-mono">{{ money(order.balance_amount) }}</span>
              </div>
              <template v-if="!order.balance_paid_at">
                <p class="summary__note">
                  {{
                    order.balance_due
                      ? $t('tracking.balance_due_text')
                      : $t('tracking.balance_later_text')
                  }}
                </p>
                <q-btn
                  v-if="balancePayable && !linkToken"
                  unelevated
                  color="primary"
                  :label="$t('tracking.pay_balance', { amount: money(order.balance_amount) })"
                  class="summary__cta"
                  :to="{ name: 'order-balance', params: { id: order.id } }"
                  data-testid="order-pay-balance"
                />
                <p v-else-if="balancePayable" class="summary__note">
                  {{ $t('tracking.balance_login') }}
                </p>
              </template>
            </div>

            <dl class="summary__facts">
              <template v-if="paymentMethod">
                <dt>{{ $t('tracking.payment') }}</dt>
                <dd>{{ paymentMethod }}</dd>
              </template>
              <template v-if="order.shipping_address">
                <dt>
                  {{
                    order.delivery_type === 'pickup'
                      ? $t('tracking.pickup')
                      : $t('tracking.delivery')
                  }}
                </dt>
                <dd>
                  <span v-if="order.shipping_recipient" class="tracking-recipient">
                    {{ order.shipping_recipient }}<br />
                  </span>
                  {{ order.shipping_address }}
                  <span v-if="order.shipping_phone"><br />{{ order.shipping_phone }}</span>
                </dd>
              </template>
            </dl>

            <q-btn
              v-if="invoice"
              outline
              color="primary"
              icon="ph:file-pdf"
              :label="$t('tracking.invoice', { number: invoice.invoice_number })"
              class="summary__cta"
              :loading="downloadingInvoice"
              data-testid="order-invoice"
              @click="onDownloadInvoice"
            />
            <p v-if="invoiceError" class="summary__error">{{ invoiceError }}</p>

            <div v-if="!linkToken" class="summary__actions">
              <q-btn
                outline
                color="primary"
                icon="ph:arrow-counter-clockwise"
                :label="$t('tracking.reorder')"
                :loading="reordering"
                data-testid="order-reorder"
                @click="onReorder"
              />
              <AskButton
                :label="$t('tracking.ask')"
                topic="order_tracking"
                context-type="order"
                :context-id="orderId"
                :subject="$t('tracking.ask_subject', { ref: reference })"
              />
              <q-btn
                v-if="canReturn"
                outline
                color="primary"
                icon="ph:arrow-u-up-left"
                :label="$t('returns.open')"
                data-testid="order-return"
                @click="returnOpen = true"
              />
              <q-btn
                v-if="canCancel"
                flat
                color="negative"
                icon="ph:x-circle"
                :label="$t('tracking.cancel')"
                data-testid="order-cancel"
                @click="cancelOpen = true"
              />
            </div>
            <AppNotice
              v-if="actionMessage"
              :tone="actionTone"
              dense
              data-testid="order-action-notice"
            >
              {{ actionMessage }}
              <template v-if="showCartLink" #action>
                <q-btn
                  flat
                  no-caps
                  :label="$t('tracking.reorder_see_cart')"
                  :to="{ name: 'cart' }"
                />
              </template>
            </AppNotice>
          </div>
        </aside>
      </div>
    </template>

    <ReturnRequestDialog
      v-if="returnsOn"
      v-model="returnOpen"
      :order-id="orderId"
      :order-reference="reference"
      @created="onReturnCreated"
    />

    <q-dialog v-model="cancelOpen">
      <q-card class="cancel-dialog" data-testid="order-cancel-dialog">
        <q-card-section>
          <h2 class="cancel-dialog__title">{{ $t('tracking.cancel_title') }}</h2>
          <p class="cancel-dialog__text">{{ $t('tracking.cancel_text') }}</p>
        </q-card-section>
        <q-card-actions align="right">
          <q-btn v-close-popup flat no-caps :label="$t('tracking.cancel_keep')" />
          <q-btn
            unelevated
            no-caps
            color="negative"
            :label="$t('tracking.cancel_confirm')"
            :loading="cancelling"
            data-testid="order-cancel-confirm"
            @click="onCancel"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>
  </q-page>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { useDepartureLabels } from '@/composables/useDepartureLabels';
import { computed, onMounted, ref, watch } from 'vue';
import { useMeta } from 'quasar';
import { NOINDEX } from '@/utils/seo';
import AskButton from '@/components/AskButton.vue';
import { useRoute, useRouter } from 'vue-router';
import { formatDate, formatDateTime, orderRef } from '@app/utils';

import AppNotice from '@app/ui/AppNotice.vue';
import ProductImage from '@/components/ProductImage.vue';
import ReturnRequestDialog from '@/components/returns/ReturnRequestDialog.vue';
import ReturnRows from '@/components/returns/ReturnRows.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import { getDeparture, type Departure } from '@/api/departures';
import { downloadInvoicePdf, getMyInvoiceForOrder, type Invoice } from '@/api/invoices';
import {
  cancelMyOrder,
  getMyOrder,
  getMyOrderLines,
  getMyOrderTracking,
  trackOrderByLink,
  type Order,
  type OrderDetail,
  type OrderLine,
  type OrderTracking,
  type OrderTrackingSegment,
} from '@/api/orders';
import { useAuthStore } from '@/stores/auth';
import { useCartStore } from '@/stores/cart';
import { useCurrencyStore } from '@/stores/currency';
import { useShopModulesStore } from '@/stores/shopModules';
import { listMyCreditNotesForOrder, type CreditNote } from '@/api/creditNotes';
import { listMyReturns, type ReturnSummary } from '@/api/returns';
import { apiErrorMessage } from '@/utils/errors';
import { amountMinus, isPositiveAmount, orderMoney } from '@/utils/money';
import {
  DELIVERY_TYPES,
  deliveryFacet as deliveryFacetIn,
  paymentFacet as paymentFacetIn,
} from '@/utils/orderStatus';
import { useTranslate } from '@/composables/useTranslate';
import type { StatusTone } from '@app/ui/statusTone';

const { t } = useI18n();
const { statusLabel } = useDepartureLabels();

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();
const currencyStore = useCurrencyStore();

const orderId = computed(() => String(route.params.id ?? ''));
// Lien signé des e-mails (`/suivi/:id?t=…`) : lecture seule, sans compte.
const linkToken = computed(() => {
  const raw = route.query.t;
  const t = Array.isArray(raw) ? raw[0] : raw;
  return typeof t === 'string' && t.length > 0 ? t : null;
});

const loading = ref(true);
const errorMessage = ref<string | null>(null);
const tracking = ref<OrderTracking | null>(null);
const order = ref<Order | OrderDetail | null>(null);
const departure = ref<Departure | null>(null);
const lines = ref<OrderLine[]>([]);
const invoice = ref<Invoice | null>(null);
const invoiceError = ref<string | null>(null);
const downloadingInvoice = ref(false);

const reference = computed(() => orderRef(order.value?.order_number, orderId.value));
useMeta(() => ({ title: t('tracking.meta_title', { ref: reference.value }), meta: NOINDEX }));

const paymentMethod = computed(() =>
  order.value && 'payment_method_name' in order.value ? order.value.payment_method_name : null,
);

// Paiement en plusieurs fois (espèces au bureau, chèques) : déjà réglé / reste.
const partialPayment = computed(() => {
  const current = order.value;
  if (!current || !('amount_paid' in current) || current.order_status_name !== 'PartiallyPaid')
    return null;
  const paid = current.amount_paid ?? '0';
  const due = current.amount_due ?? '0';
  return Number(due) > 0 ? { paid, due } : null;
});

const tr = useTranslate();
const paymentFacet = (name: string | null | undefined) => paymentFacetIn(name, tr);
const deliveryFacet = (name: string | null | undefined) => deliveryFacetIn(name, tr);

const deliveryLabel = computed(() => {
  const type = order.value?.delivery_type;
  if (!type) return null;
  return DELIVERY_TYPES.includes(type) ? t(`order_status.delivery_type.${type}`) : type;
});

// The promo code's part of the discount (the rest is the configurations').
const codeDiscountAmount = computed(() =>
  amountMinus(order.value?.discount_amount, order.value?.pack_discount_amount),
);

function money(raw: string): string {
  return orderMoney(raw, order.value?.currency, currencyStore.reference);
}

// Le solde peut se régler dès que l'acompte est encaissé, pas seulement
// quand il est demandé.
const UNPAID_STATUSES = new Set([
  'Pending',
  'AwaitingPayment',
  'PaymentFailed',
  'Cancelled',
  'Refunded',
]);
/** Amount of the first payment still to make online, or null. */
const firstPaymentDue = computed<string | null>(() => {
  const detail = order.value as OrderDetail | null;
  if (!detail || !detail.pay_now_kind || detail.pay_now_kind === 'balance') return null;
  return Number.parseFloat(detail.pay_now_amount ?? '0') > 0
    ? (detail.pay_now_amount ?? null)
    : null;
});

const balancePayable = computed(() => {
  const o = order.value;
  return (
    !!o &&
    o.payment_plan === 'deposit' &&
    !o.balance_paid_at &&
    !UNPAID_STATUSES.has(o.order_status_name ?? '')
  );
});

const sortedSegments = computed(() =>
  [...(tracking.value?.trackings ?? [])].sort((a, b) => a.sequence_order - b.sequence_order),
);

const SHIPPING_LABELS = new Set([
  'unknown',
  'pending',
  'preparing',
  'ready',
  'shipped',
  'in_transit',
  'customs',
  'out_for_delivery',
  'delivered',
  'cancelled',
  'returned',
]);

function humanize(code: string): string {
  const text = code.replace(/[_-]+/g, ' ').trim().toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function shippingLabel(code: string): string {
  return SHIPPING_LABELS.has(code) ? t(`tracking.ship.${code}`) : humanize(code);
}

function shippingTone(code: string): StatusTone {
  if (code === 'delivered') return 'ok';
  if (code === 'cancelled' || code === 'returned' || code.endsWith('_failed')) return 'danger';
  return 'neutral';
}

const MODE_LABELS = new Set(['air', 'sea', 'road', 'pickup']);

/** « France → Papeete (avion) », sinon le libellé de la route. */
function legLabel(segment: OrderTrackingSegment): string | null {
  const from = segment.from_place_name;
  const to = segment.to_place_name;
  if (!from || !to) return segment.route_label;
  const mode = segment.mode
    ? MODE_LABELS.has(segment.mode)
      ? t(`tracking.mode.${segment.mode}`)
      : segment.mode
    : null;
  return mode ? `${from} → ${to} (${mode})` : `${from} → ${to}`;
}

/** Seules les vraies notes transporteur s'affichent, pas les métadonnées
 * internes historiquement rangées au même endroit (« origin=…; sequence=1 »). */
function customerNote(note: string | null): string | null {
  if (!note) return null;
  if (/\b(origin|segment|sequence|quantity)=/.test(note)) return null;
  return note;
}

const SCENARIO_LABELS = new Set(['supplier_delay', 'parcel_split', 'segment_failure']);

function scenarioLabel(code: string): string {
  return SCENARIO_LABELS.has(code) ? t(`tracking.scenario.${code}`) : humanize(code);
}

const NOT_FOUND = {
  get notFound() {
    return t('tracking.not_found');
  },
  get forbidden() {
    return t('tracking.forbidden');
  },
};

async function onDownloadInvoice() {
  if (!invoice.value) return;
  downloadingInvoice.value = true;
  invoiceError.value = null;
  try {
    await downloadInvoicePdf(invoice.value);
  } catch (err) {
    invoiceError.value = apiErrorMessage(err) ?? t('tracking.invoice_failed');
  } finally {
    downloadingInvoice.value = false;
  }
}

const cartStore = useCartStore();
/** Only the account's detail (not the e-mail link) says whether it may be cancelled. */
const canCancel = computed(
  () => !!order.value && 'can_cancel' in order.value && order.value.can_cancel === true,
);
// Returns (module off by default): the account's detail only, not the e-mail link.
const shopModules = useShopModulesStore();
const returnsOn = computed(() => !linkToken.value && shopModules.isOn('returns', false));
const canReturn = computed(
  () =>
    returnsOn.value &&
    !!order.value &&
    'can_return' in order.value &&
    order.value.can_return === true,
);
const returnOpen = ref(false);
const orderReturns = ref<ReturnSummary[]>([]);
const orderCreditNotes = ref<CreditNote[]>([]);

async function loadReturns() {
  orderReturns.value = returnsOn.value
    ? await listMyReturns({ orderId: orderId.value }).catch(() => [])
    : [];
  // The credit notes of refunded returns: a failure only hides the links.
  orderCreditNotes.value = orderReturns.value.some((item) => item.refund_state === 'refunded')
    ? await listMyCreditNotesForOrder(orderId.value).catch(() => [])
    : [];
}

async function onReturnCreated() {
  // The units asked for are no longer returnable: refresh the order's offer.
  const [detail] = await Promise.allSettled([getMyOrder(orderId.value), loadReturns()]);
  if (detail.status === 'fulfilled') order.value = detail.value;
}

const reordering = ref(false);
const cancelOpen = ref(false);
const cancelling = ref(false);
const actionMessage = ref<string | null>(null);
const actionTone = ref<'success' | 'warning' | 'error'>('success');
const showCartLink = ref(false);

function notify(message: string, tone: 'success' | 'warning' | 'error', cartLink = false) {
  actionMessage.value = message;
  actionTone.value = tone;
  showCartLink.value = cartLink;
}

async function onReorder() {
  reordering.value = true;
  try {
    const { added, skipped } = await cartStore.reorder(orderId.value);
    if (added === 0) notify(t('tracking.reorder_none'), 'warning');
    else if (skipped > 0) notify(t('tracking.reorder_partly', { added, skipped }), 'warning', true);
    else notify(t('tracking.reorder_done'), 'success', true);
  } catch (err) {
    notify(apiErrorMessage(err) ?? t('tracking.reorder_failed'), 'error');
  } finally {
    reordering.value = false;
  }
}

async function onCancel() {
  cancelling.value = true;
  try {
    order.value = await cancelMyOrder(orderId.value);
    cancelOpen.value = false;
    notify(t('tracking.cancel_done'), 'success');
  } catch {
    cancelOpen.value = false;
    notify(t('tracking.cancel_failed'), 'error');
  } finally {
    cancelling.value = false;
  }
}

async function loadDeparture(id: string | null | undefined) {
  departure.value = id ? await getDeparture(id).catch(() => null) : null;
}

async function loadFromLink(token: string) {
  try {
    const tracked = await trackOrderByLink(orderId.value, token);
    tracking.value = tracked.tracking;
    order.value = tracked.order;
    lines.value = tracked.lines;
    await loadDeparture(tracked.order.grouped_departure_id);
  } catch (err) {
    errorMessage.value = apiErrorMessage(err, NOT_FOUND) ?? t('tracking.link_invalid');
  }
}

async function loadMine() {
  // Le suivi porte la page ; la commande, les lignes et la facture sont
  // chargées au mieux et ne la bloquent pas.
  const [trackingResult, orderResult, linesResult, invoicesResult] = await Promise.allSettled([
    getMyOrderTracking(orderId.value),
    getMyOrder(orderId.value),
    getMyOrderLines(orderId.value),
    getMyInvoiceForOrder(orderId.value),
    loadReturns(),
  ]);
  if (trackingResult.status === 'rejected') {
    errorMessage.value =
      apiErrorMessage(trackingResult.reason, NOT_FOUND) ?? t('tracking.load_failed');
    return;
  }
  tracking.value = trackingResult.value;
  lines.value = linesResult.status === 'fulfilled' ? linesResult.value : [];
  if (invoicesResult.status === 'fulfilled') {
    invoice.value = invoicesResult.value;
  }
  if (orderResult.status === 'fulfilled') {
    order.value = orderResult.value;
    await loadDeparture(orderResult.value.grouped_departure_id);
  }
}

async function load() {
  const token = linkToken.value;
  if (!token && !authStore.isAuthenticated) {
    await router.replace({
      name: 'login',
      query: { redirect: `/mon-compte/commandes/${orderId.value}` },
    });
    return;
  }
  loading.value = true;
  errorMessage.value = null;
  tracking.value = null;
  order.value = null;
  lines.value = [];
  invoice.value = null;
  departure.value = null;
  orderReturns.value = [];
  orderCreditNotes.value = [];
  if (token) await loadFromLink(token);
  else await loadMine();
  loading.value = false;
}

onMounted(load);
// Le routeur réutilise le composant d'une commande à l'autre.
watch(orderId, (next, previous) => {
  if (next && next !== previous) void load();
});
// A direct load (the « return refunded » e-mail's link) can mount the page
// before the shop configuration says the returns module is on: read the
// returns once it does.
watch(returnsOn, (on, was) => {
  if (on && !was && orderId.value) void loadReturns();
});
</script>

<style scoped lang="scss">
.summary__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 16px;
}

.cancel-dialog {
  max-width: 440px;
}

.cancel-dialog__title {
  margin: 0 0 8px;
  font-size: 1.1rem;
  font-weight: 600;
}

.cancel-dialog__text {
  margin: 0;
  color: var(--n-ink-2);
}

.order__back {
  margin-bottom: 20px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
  color: var(--n-ink-2);
  text-decoration: none;

  &:hover {
    color: var(--n-accent);
  }
}

.order__loading {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.order__head {
  margin-bottom: 32px;
}

.order__ref {
  font-weight: 600;
  letter-spacing: -0.02em;
}

.order__date {
  margin: 8px 0 0;
  color: var(--n-ink-2);
}

.order__tags {
  margin-top: 14px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;

  .status-tag + .status-tag {
    margin-left: 0;
  }
}

.order__notice {
  margin-bottom: 16px;
}

.order__layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: 64px;
  align-items: start;

  @media (max-width: 1023px) {
    grid-template-columns: minmax(0, 1fr);
    gap: 40px;
  }
}

.order__aside {
  position: sticky;
  top: 88px;

  @media (max-width: 1023px) {
    position: static;
    order: -1;
  }
}

.departure {
  display: flex;
  gap: 14px;
}

.departure__icon {
  flex-shrink: 0;
  color: var(--n-ink-2);
}

.departure__title {
  margin: 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-weight: 500;
}

.departure__text {
  margin: 4px 0 0;
  font-size: 14px;
  color: var(--n-ink-2);
}

.line {
  align-items: flex-start;
}

.line__media {
  flex-shrink: 0;
  width: 72px;
  display: block;
}

.line__brand {
  font-size: 13px;
  color: var(--n-ink-2);
}

.line__total {
  flex-shrink: 0;
  font-weight: 600;
  white-space: nowrap;

  @media (max-width: 599px) {
    margin-left: 86px;
  }
}

.legs {
  margin: 0;
  padding: 0;
  list-style: none;
}

.legs__empty p {
  margin: 0;
}

.leg {
  position: relative;
  padding: 0 0 28px 28px;

  &::before {
    content: '';
    position: absolute;
    left: 5px;
    top: 16px;
    bottom: 0;
    width: 1px;
    background: var(--n-line-2);
  }

  &:last-child {
    padding-bottom: 0;

    &::before {
      display: none;
    }
  }
}

.leg__dot {
  position: absolute;
  left: 0;
  top: 5px;
  width: 11px;
  height: 11px;
  border: 2px solid var(--n-ink-3);
  border-radius: var(--n-radius-pill);
  background: var(--n-bg);

  .leg--current & {
    border-color: var(--n-accent);
    background: var(--n-accent);
  }
}

.leg__body {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.leg__title {
  font-weight: 500;
}

.leg__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 14px;
  color: var(--n-ink-2);
}

.leg__link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.leg__time {
  font-size: 12px;
  color: var(--n-ink-3);
}

.consolidations {
  margin-top: 24px;
}

.summary__title {
  margin: 0 0 16px;
  font-size: 16px;
  font-weight: 600;
}

.summary__block {
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--n-line-2);
}

.summary__note {
  margin: 12px 0 0;
  font-size: 13px;
  color: var(--n-ink-2);
}

.summary__cta {
  width: 100%;
  min-height: 44px;
  margin-top: 16px;
}

.summary__facts {
  margin: 20px 0 0;
  padding-top: 16px;
  border-top: 1px solid var(--n-line-2);
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 8px 16px;
  font-size: 14px;

  dt {
    color: var(--n-ink-3);
  }

  dd {
    margin: 0;
  }
}

.summary__error {
  margin: 8px 0 0;
  font-size: 13px;
  color: var(--n-danger);
}
</style>
