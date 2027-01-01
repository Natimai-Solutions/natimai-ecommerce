<template>
  <q-page class="admin-page">
    <PageHeader
      :title="order?.order_number ?? $t('order.order_n', { id: orderId.slice(0, 8) })"
      :back="{ to: '/orders', label: $t('order.orders') }"
      :hint="order ? $t('order.placed_on', { date: formatDateTime(order.created_at) }) : undefined"
    >
      <template v-if="order" #tags>
        <StatusTag
          data-testid="order-status"
          :label="orderStatusLabel(order.status)"
          :tone="orderStatusTone(order.status)"
          :icon="toneIcon(orderStatusTone(order.status))"
        />
        <template v-if="order.payment_plan === 'deposit'">
          <StatusTag
            v-if="order.balance_paid_at"
            tone="ok"
            icon="ph:hand-coins"
            :label="$t('order.balance_paid')"
          />
          <StatusTag
            v-else-if="order.balance_requested_at"
            tone="warn"
            icon="ph:hand-coins"
            :label="$t('order.balance_requested')"
          />
          <StatusTag v-else tone="neutral" icon="ph:hand-coins" :label="$t('order.deposit')" />
        </template>
      </template>
      <template #actions>
        <q-btn
          flat
          no-caps
          icon="ph:arrow-clockwise"
          :label="$t('common.refresh')"
          data-testid="order-refresh"
          :loading="loading"
          @click="load"
        />
      </template>
    </PageHeader>

    <AppNotice v-if="error" tone="error" class="q-mb-md">{{ error }}</AppNotice>

    <div v-if="loading" class="text-center q-pa-lg">
      <q-spinner size="2em" />
    </div>

    <div v-else-if="order" class="order-layout-container">
      <div class="order-layout">
        <!-- Contenu principal : articles, paiements, transport -->
        <div class="order-main">
          <!-- Lines -->
          <section class="app-section" aria-labelledby="order-lines-title">
            <div class="app-section__head">
              <h2 id="order-lines-title" class="app-section__title">{{ $t('order.items') }}</h2>
            </div>
            <q-markup-table flat bordered dense>
              <thead>
                <tr>
                  <th class="text-left">{{ $t('order.product') }}</th>
                  <th class="text-right">{{ $t('order.qty') }}</th>
                  <th class="text-right">{{ $t('order.unit_ttc') }}</th>
                  <th class="text-right">{{ $t('order.total_ttc') }}</th>
                  <th class="text-right">{{ $t('order.total_ht') }}</th>
                  <template v-if="canManage">
                    <th class="text-right">{{ $t('order.cost') }}</th>
                    <th class="text-right">{{ $t('order.margin_ht') }}</th>
                  </template>
                </tr>
              </thead>
              <tbody>
                <tr v-for="line in order.lines" :key="line.product_id">
                  <td class="text-left">
                    {{ line.product_name || line.product_id.slice(0, 8) }}
                    <div
                      v-if="line.import_mode_label"
                      class="text-caption text-subtle"
                      data-testid="order-line-import-mode"
                    >
                      {{ $t('order.import_mode', { mode: line.import_mode_label }) }}
                    </div>
                  </td>
                  <td class="text-right font-mono">{{ line.quantity }}</td>
                  <td class="text-right font-mono">{{ money(line.unit_price) }}</td>
                  <td class="text-right font-mono">{{ money(line.line_total) }}</td>
                  <td class="text-right font-mono text-muted">
                    {{ money(line.line_total_excl_tax) }}
                  </td>
                  <td v-if="canManage" class="text-right font-mono text-muted">
                    {{ money(line.line_cost) }}
                  </td>
                  <td v-if="canManage" class="text-right" data-testid="order-line-margin">
                    <template v-if="line.line_margin != null">
                      <span class="font-mono" :class="{ 'text-negative': line.line_margin < 0 }">{{
                        money(line.line_margin)
                      }}</span>
                      <span v-if="line.margin_pct != null" class="text-caption text-subtle">
                        {{ formatPercent(line.margin_pct, 1) }}
                      </span>
                    </template>
                    <span v-else class="text-subtle">
                      —
                      <q-tooltip>{{ $t('order.unknown_cost') }}</q-tooltip>
                    </span>
                  </td>
                </tr>
                <tr v-if="order.lines.length === 0">
                  <td :colspan="canManage ? 7 : 5" class="text-center text-subtle">
                    {{ $t('order.no_items') }}
                  </td>
                </tr>
              </tbody>
            </q-markup-table>
            <div v-if="canManage && order.margin" class="order-margin" data-testid="order-margin">
              <span class="text-muted">{{ $t('order.gross_margin') }}</span>
              <strong
                class="font-mono"
                :class="{ 'text-negative': order.margin.margin < 0 }"
                data-testid="order-margin-amount"
                >{{ money(order.margin.margin) }}</strong
              >
              <span v-if="order.margin.margin_pct != null" class="text-muted">
                {{
                  $t('order.margin_pct', {
                    pct: formatPercent(order.margin.margin_pct, 1),
                    revenue: money(order.margin.goods_excl_tax),
                    cost: money(order.margin.goods_cost),
                  })
                }}
              </span>
              <span v-if="!order.margin.complete" class="text-caption text-warning">
                {{ $t('order.no_cost_lines', { n: order.margin.lines_without_cost }) }}
              </span>
            </div>
          </section>

          <!-- Return requests of the order (chantier « Retours », lot 3) -->
          <section
            v-if="orderReturns.length"
            class="app-section"
            aria-labelledby="order-returns-title"
            data-testid="order-returns"
          >
            <div class="app-section__head">
              <h2 id="order-returns-title" class="app-section__title">
                {{ $t('returns.order_section') }}
              </h2>
              <p class="app-section__hint">{{ $t('returns.order_section_hint') }}</p>
            </div>
            <q-list bordered separator class="rounded-borders">
              <q-item
                v-for="ret in orderReturns"
                :key="ret.id"
                clickable
                :to="`/returns/${ret.id}`"
                :data-testid="`order-return-${ret.number}`"
              >
                <q-item-section>
                  <q-item-label class="font-mono">{{ ret.number }}</q-item-label>
                  <q-item-label caption>
                    {{ returnReasonLabel(ret.reason) }} —
                    {{ $t('returns.n_units', { n: ret.units }) }} —
                    {{ formatDate(ret.requested_at) }}
                  </q-item-label>
                </q-item-section>
                <q-item-section side>
                  <StatusTag
                    :label="returnStatusLabel(ret.status)"
                    :tone="returnStatusTone(ret.status)"
                    :icon="toneIcon(returnStatusTone(ret.status))"
                  />
                </q-item-section>
              </q-item>
            </q-list>
          </section>

          <!-- Payments -->
          <section class="app-section" aria-labelledby="order-payments-title">
            <div class="app-section__head">
              <h2 id="order-payments-title" class="app-section__title">
                {{ $t('order.payments') }}
              </h2>
            </div>
            <AppNotice v-if="refundNotice" tone="success" dense class="q-mb-sm">
              {{ refundNotice }}
            </AppNotice>
            <q-markup-table flat bordered dense>
              <thead>
                <tr>
                  <th class="text-left">{{ $t('order.type') }}</th>
                  <th class="text-left">{{ $t('order.reference') }}</th>
                  <th class="text-left">{{ $t('order.status') }}</th>
                  <th class="text-right">{{ $t('order.amount') }}</th>
                  <th class="text-left">{{ $t('order.date') }}</th>
                  <th v-if="canCollect" class="text-right">{{ $t('order.actions') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="p in order.payments" :key="p.payment_id">
                  <td class="text-left">
                    {{ providerLabel(p.provider_code) }}
                    <q-chip
                      v-if="p.kind !== 'full'"
                      dense
                      size="sm"
                      class="q-ml-xs"
                      :label="PAYMENT_KIND_LABELS[p.kind] ?? p.kind"
                    />
                  </td>
                  <td class="text-left font-mono">{{ p.provider_reference || '—' }}</td>
                  <td class="text-left">{{ p.status || '—' }}</td>
                  <td class="text-right">
                    <div class="font-mono">{{ money(p.amount) }}</div>
                    <div
                      v-if="p.accepts_receipts && (p.received_amount ?? 0) > 0"
                      class="text-caption text-warning"
                    >
                      {{ $t('order.received') }}
                      <span class="font-mono">{{ money(p.received_amount ?? 0) }}</span>
                    </div>
                  </td>
                  <td class="text-left">{{ formatDateTime(p.created_at) }}</td>
                  <td v-if="canCollect" class="text-right">
                    <PaymentDecisionActions
                      v-if="p.awaiting_validation"
                      :payment="p"
                      @done="onDecisionDone"
                    />
                    <q-btn
                      v-if="canCapture(p)"
                      flat
                      dense
                      no-caps
                      icon="ph:money"
                      :label="$t('order.capture')"
                      :loading="capturingId === p.payment_id"
                      @click="captureRow(p)"
                    />
                    <q-btn
                      v-if="canRefund(p)"
                      flat
                      dense
                      no-caps
                      color="negative"
                      icon="ph:arrow-u-up-left"
                      :label="$t('order.refund')"
                      @click="openRefund(p)"
                    />
                    <q-btn
                      v-if="(p.pending_refund_amount ?? 0) > 0"
                      flat
                      dense
                      no-caps
                      icon="ph:check-circle"
                      data-testid="order-refund-confirm"
                      :label="
                        $t('order.refund_confirm', {
                          amount: money(p.pending_refund_amount ?? 0),
                        })
                      "
                      :loading="confirmingRefundId === p.payment_id"
                      @click="confirmRefundRow(p)"
                    >
                      <q-tooltip>{{ $t('order.refund_confirm_hint') }}</q-tooltip>
                    </q-btn>
                  </td>
                </tr>
                <tr v-if="order.payments.length === 0">
                  <td :colspan="canCollect ? 6 : 5" class="text-center text-subtle">
                    {{ $t('order.no_payment') }}
                  </td>
                </tr>
              </tbody>
            </q-markup-table>

            <div v-if="order.receipts?.length" class="order-receipts">
              <h3 class="admin-subtitle">{{ $t('order.receipts') }}</h3>
              <q-markup-table flat bordered dense data-testid="order-receipts">
                <thead>
                  <tr>
                    <th class="text-left">{{ $t('order.received_on') }}</th>
                    <th class="text-right">{{ $t('order.amount') }}</th>
                    <th class="text-left">{{ $t('order.mode') }}</th>
                    <th class="text-left">{{ $t('order.reference') }}</th>
                    <th class="text-left">{{ $t('order.note') }}</th>
                    <th class="text-right"></th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="r in order.receipts"
                    :key="r.id"
                    :class="{ 'receipt--cancelled': !r.is_active }"
                  >
                    <td class="text-left">{{ formatDateTime(r.received_at) }}</td>
                    <td class="text-right font-mono">{{ money(Number(r.amount)) }}</td>
                    <td class="text-left">{{ RECEIPT_METHOD_LABELS[r.method] ?? r.method }}</td>
                    <td class="text-left font-mono">{{ r.reference || '—' }}</td>
                    <td class="text-left">{{ r.note || '' }}</td>
                    <td class="text-right">
                      <StatusTag
                        v-if="!r.is_active"
                        tone="danger"
                        icon="ph:x-circle"
                        :label="
                          $t('order.cancelled', {
                            reason: r.cancel_reason ? ` : ${r.cancel_reason}` : '',
                          })
                        "
                      />
                      <q-btn
                        v-else-if="canCollect && receiptCancellable(r)"
                        flat
                        dense
                        no-caps
                        color="negative"
                        icon="ph:arrow-counter-clockwise"
                        :label="$t('order.cancel')"
                        @click="openCancelReceipt(r)"
                      >
                        <q-tooltip>{{ $t('order.cancel_hint') }}</q-tooltip>
                      </q-btn>
                    </td>
                  </tr>
                </tbody>
              </q-markup-table>
            </div>
          </section>

          <!-- Transport (journey legs, carrier hand-over) -->
          <section class="app-section" aria-labelledby="order-transport-title">
            <div class="app-section__head">
              <h2 id="order-transport-title" class="app-section__title">
                {{ $t('order.transport') }}
              </h2>
              <p v-if="order.delivery_type" class="app-section__hint">
                {{ $t('order.chosen_mode', { mode: prettifyMode(order.delivery_type) }) }}
              </p>
              <q-btn
                v-if="canManage"
                flat
                dense
                no-caps
                icon="ph:package"
                :label="$t('order.logistics_page')"
                to="/shipping"
                class="app-section__action"
              />
            </div>
            <div v-if="journeyUnpaid || journeyNotice || journeyError" class="admin-notices">
              <AppNotice v-if="journeyUnpaid" tone="warn" dense>
                {{ $t('shipping.unpaid_blocked') }}
              </AppNotice>
              <AppNotice v-if="journeyNotice" tone="success" dense>{{ journeyNotice }}</AppNotice>
              <AppNotice v-if="journeyError" tone="error" dense>{{ journeyError }}</AppNotice>
            </div>
            <q-markup-table flat bordered dense>
              <thead>
                <tr>
                  <th class="text-left">#</th>
                  <th class="text-left">{{ $t('order.leg') }}</th>
                  <th class="text-left">{{ $t('order.status') }}</th>
                  <th class="text-left">{{ $t('order.carrier_h') }}</th>
                  <th class="text-left">{{ $t('order.tracking_no') }}</th>
                  <th v-if="canManage" class="text-right">{{ $t('order.actions') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="leg in journey"
                  :key="leg.tracking_id"
                  :class="{ 'leg--current': leg.is_current }"
                >
                  <td class="text-left font-mono">{{ leg.sequence_order }}</td>
                  <td class="text-left">
                    <div>{{ leg.route_name || '—' }}</div>
                    <div class="text-caption text-muted">
                      {{ leg.from_place || '?' }} → {{ leg.to_place || '?' }}
                      <span v-if="leg.mode">({{ leg.mode }})</span>
                    </div>
                  </td>
                  <td class="text-left">
                    <StatusTag
                      :tone="
                        leg.status_code === 'cancelled'
                          ? 'danger'
                          : leg.is_terminal
                            ? 'ok'
                            : 'neutral'
                      "
                      :icon="
                        leg.status_code === 'cancelled'
                          ? 'ph:prohibit'
                          : leg.is_terminal
                            ? 'ph:check-circle'
                            : leg.is_current
                              ? 'ph:truck'
                              : 'ph:circle'
                      "
                      :label="leg.status_name || leg.status_code || '—'"
                    />
                  </td>
                  <td class="text-left">
                    {{ leg.carrier_name || (leg.tracking_ref ? $t('order.internal') : '—') }}
                  </td>
                  <td class="text-left font-mono">
                    <a
                      v-if="leg.tracking_url"
                      :href="leg.tracking_url"
                      target="_blank"
                      rel="noopener noreferrer"
                      class="admin-link"
                      >{{ leg.tracking_ref }}</a
                    >
                    <span v-else>{{ leg.tracking_ref || '—' }}</span>
                  </td>
                  <td v-if="canManage" class="text-right">
                    <!-- Order cancelled or refunded: parcel recovered or stopped. -->
                    <q-btn
                      v-if="leg.can_cancel_by_hand"
                      flat
                      dense
                      no-caps
                      color="negative"
                      icon="ph:prohibit"
                      :label="$t('shipping.cancel_shipment')"
                      @click="cancelLeg(leg)"
                    />
                    <q-btn
                      flat
                      dense
                      no-caps
                      icon="ph:truck"
                      :label="$t('order.hand_over')"
                      :disable="
                        leg.is_terminal || leg.status_code === 'shipped' || leg.order_unpaid
                      "
                      @click="openShip(leg)"
                    >
                      <q-tooltip max-width="320px">
                        {{ $t('order.hand_over_tip') }}
                      </q-tooltip>
                    </q-btn>
                    <q-btn
                      v-if="!leg.is_final_leg"
                      flat
                      dense
                      no-caps
                      icon="ph:skip-forward"
                      :label="$t('order.next_leg')"
                      :disable="leg.is_terminal || leg.order_unpaid"
                      @click="advanceLeg(leg)"
                    />
                    <q-btn
                      v-else
                      flat
                      dense
                      no-caps
                      icon="ph:check-circle"
                      color="positive"
                      :label="$t('order.deliver')"
                      :disable="!leg.can_deliver"
                      @click="deliverLeg(leg)"
                    >
                      <q-tooltip
                        v-if="!leg.can_deliver && !leg.is_terminal && !leg.order_unpaid"
                        max-width="280px"
                      >
                        {{ $t('shipping.not_arrived') }}
                      </q-tooltip>
                    </q-btn>
                  </td>
                </tr>
                <tr v-if="journey.length === 0">
                  <td :colspan="canManage ? 6 : 5" class="text-center text-subtle">
                    {{ journeyLoading ? $t('common.loading') : $t('order.no_leg') }}
                  </td>
                </tr>
              </tbody>
            </q-markup-table>
          </section>
        </div>

        <!-- Colonne latérale : récapitulatif, suivi, client -->
        <aside class="order-side">
          <!-- Amounts -->
          <div class="app-panel">
            <div class="order-panel__head">
              <h2 class="admin-subtitle q-mb-none">{{ $t('order.summary') }}</h2>
              <q-btn
                v-if="canManage"
                flat
                dense
                no-caps
                icon="ph:piggy-bank"
                :label="$t('order.credit')"
                @click="openCredit"
              >
                <q-tooltip>{{ $t('order.credit_tip') }}</q-tooltip>
              </q-btn>
              <q-btn
                v-if="canManage && (loyalty?.rules.enabled || (loyalty && loyalty.points > 0))"
                flat
                dense
                no-caps
                icon="ph:star"
                :label="$t('order.loyalty')"
                data-testid="order-loyalty"
                @click="openLoyalty"
              >
                <q-tooltip>{{ $t('order.loyalty_tip') }}</q-tooltip>
              </q-btn>
            </div>
            <AppNotice
              v-if="storeCredit && Number(storeCredit.balance) > 0"
              tone="success"
              dense
              class="q-mb-md"
            >
              {{ $t('order.credit_available') }}
              <span class="font-mono">{{ money(Number(storeCredit.balance)) }}</span>
            </AppNotice>
            <div class="app-kv">
              <span>{{ $t('order.subtotal') }}</span>
              <span class="font-mono">{{ money(order.subtotal_amount) }}</span>
            </div>
            <div class="app-kv">
              <span>{{ $t('order.shipping') }}</span>
              <span class="font-mono">{{ money(order.shipping_fee_amount) }}</span>
            </div>
            <div class="app-kv">
              <span>{{ $t('order.payment_fee') }}</span>
              <span class="font-mono">{{ money(order.payment_fee_amount) }}</span>
            </div>
            <!-- Two rows: the promo code's part, the configurations' part. -->
            <div v-if="order.discount_code" class="app-kv app-kv--credit">
              <span
                >{{ $t('order.discount') }}
                <span class="font-mono">{{ order.discount_code }}</span></span
              >
              <span class="font-mono"
                >-{{
                  money(
                    Math.max((order.discount_amount ?? 0) - (order.pack_discount_amount ?? 0), 0),
                  )
                }}</span
              >
            </div>
            <div v-if="(order.pack_discount_amount ?? 0) > 0" class="app-kv app-kv--credit">
              <span
                >{{ $t('order.pack_discount') }}
                <small v-if="order.pack_discounts?.length">{{
                  order.pack_discounts
                    .map((p) => (p.times > 1 ? `${p.name} × ${p.times}` : p.name))
                    .join(', ')
                }}</small></span
              >
              <span class="font-mono">-{{ money(order.pack_discount_amount ?? 0) }}</span>
            </div>
            <div v-if="order.deposit_fee_amount > 0" class="app-kv">
              <span>{{ $t('order.deposit_fee') }}</span>
              <span class="font-mono">{{ money(order.deposit_fee_amount) }}</span>
            </div>
            <div class="app-kv app-kv--total">
              <span>{{ $t('order.total') }}</span>
              <span class="font-mono">{{ money(order.total_amount) }}</span>
            </div>
            <div v-if="order.payment_plan === 'deposit'" class="order-deposit">
              <div class="app-kv">
                <span>{{ $t('order.deposit_at_order') }}</span>
                <span class="font-mono">{{ money(order.deposit_amount) }}</span>
              </div>
              <div class="app-kv">
                <span>
                  {{ $t('order.balance') }}
                  <span class="order-deposit__caption">
                    <template v-if="order.balance_paid_at">{{
                      $t('order.paid_on', { date: formatDateTime(order.balance_paid_at) })
                    }}</template>
                    <template v-else-if="order.balance_requested_at">{{
                      $t('order.requested_on', { date: formatDateTime(order.balance_requested_at) })
                    }}</template>
                    <template v-else>{{ $t('order.auto_requested') }}</template>
                  </span>
                </span>
                <span class="font-mono">{{ money(order.balance_amount) }}</span>
              </div>
              <q-btn
                v-if="canCollect && !order.balance_paid_at"
                flat
                dense
                no-caps
                size="sm"
                icon="ph:envelope-simple"
                class="q-mt-sm"
                :label="
                  order.balance_requested_at ? $t('order.resend') : $t('order.request_balance')
                "
                :loading="requestingBalance"
                @click="sendBalanceRequest"
              />
            </div>
          </div>

          <!-- Encaissé / reste dû -->
          <div class="app-panel" data-testid="order-money">
            <h2 class="admin-subtitle">{{ $t('order.collections') }}</h2>
            <div class="app-kv">
              <span>{{ $t('order.collected') }}</span>
              <span class="font-mono" data-testid="order-amount-paid">{{
                money(order.amount_paid ?? 0)
              }}</span>
            </div>
            <div class="app-kv app-kv--total">
              <span>{{ $t('order.due') }}</span>
              <span class="font-mono" data-testid="order-amount-due">{{
                money(order.amount_due ?? 0)
              }}</span>
            </div>
            <q-btn
              v-if="canCollect && (order.next_part_due ?? 0) > 0"
              color="primary"
              unelevated
              no-caps
              icon="ph:hand-coins"
              class="full-width q-mt-md"
              :label="$t('order.record_payment')"
              data-testid="order-counter-payment"
              @click="openCounterPayment"
            />
            <p
              v-if="(order.next_part_due ?? 0) > 0 && order.next_part_kind !== 'full'"
              class="admin-hint q-mt-sm q-mb-none"
            >
              {{
                $t('order.part_due', {
                  kind: PAYMENT_KIND_LABELS[order.next_part_kind ?? 'full']?.toLowerCase(),
                  amount: money(order.next_part_due ?? 0),
                })
              }}
            </p>
          </div>

          <!-- Status + grouped departure -->
          <div class="app-panel">
            <h2 class="admin-subtitle">{{ $t('order.follow_up') }}</h2>
            <div v-if="!canManage" class="app-kv" data-testid="order-status-readonly">
              <span>{{ $t('order.status') }}</span>
              <span>{{ orderStatusLabel(order.status) }}</span>
            </div>
            <div v-else class="order-panel__fields">
              <q-select
                :model-value="order.status"
                :options="statusOptions"
                :label="$t('order.change_status')"
                dense
                outlined
                emit-value
                map-options
                :loading="statusSaving"
                @update:model-value="changeStatus"
              />
              <q-select
                :model-value="order.grouped_departure_id"
                :options="departureOptions"
                :label="$t('order.departure')"
                dense
                outlined
                emit-value
                map-options
                :loading="departureSaving"
                @update:model-value="setDeparture"
              />
            </div>
          </div>

          <!-- Client -->
          <div class="app-panel">
            <h2 class="admin-subtitle">{{ $t('order.customer') }}</h2>
            <dl class="admin-dl">
              <dt>{{ $t('order.customer') }}</dt>
              <dd>{{ order.user_name || order.user_email || order.user_id.slice(0, 8) }}</dd>
              <template v-if="order.user_email">
                <dt>{{ $t('order.email') }}</dt>
                <dd class="order-panel__wrap">{{ order.user_email }}</dd>
              </template>
              <dt>{{ $t('order.delivery') }}</dt>
              <dd class="order-panel__wrap" data-testid="order-shipping">
                <div v-if="order.shipping_recipient" class="text-weight-medium">
                  {{ order.shipping_recipient }}
                </div>
                {{ order.shipping_address || '—' }}
                <div v-if="order.shipping_phone" class="font-mono">
                  {{ order.shipping_phone }}
                </div>
              </dd>
              <template v-if="order.billing_address">
                <dt>{{ $t('order.billing') }}</dt>
                <dd class="order-panel__wrap" data-testid="order-billing">
                  <div v-if="order.billing_name" class="text-weight-medium">
                    {{ order.billing_name }}
                  </div>
                  {{ order.billing_address }}
                  <div v-if="order.billing_tax_id" class="font-mono">
                    {{ $t('order.tax_id', { id: order.billing_tax_id }) }}
                  </div>
                </dd>
              </template>
              <template v-if="order.notes">
                <dt>{{ $t('order.notes') }}</dt>
                <dd class="order-panel__wrap">{{ order.notes }}</dd>
              </template>
            </dl>
          </div>
        </aside>
      </div>

      <!-- Ship dialog (carrier + tracking ref) -->
      <q-dialog v-model="shipDialog">
        <q-card class="app-dialog">
          <q-card-section class="app-dialog__head">
            <h2 class="app-dialog__title">{{ $t('order.hand_over_title') }}</h2>
          </q-card-section>
          <q-form @submit.prevent="submitShip">
            <q-card-section class="q-gutter-sm">
              <AppNotice v-if="shipError" tone="error" dense>{{ shipError }}</AppNotice>
              <q-select
                v-model="shipCarrierId"
                :options="carrierOptions"
                :label="$t('order.carrier')"
                outlined
                dense
                emit-value
                map-options
              />
              <q-input
                v-model="shipRef"
                :label="$t('order.tracking')"
                :hint="$t('order.tracking_hint')"
                outlined
                dense
                autofocus
              />
            </q-card-section>
            <q-card-actions align="right" class="app-dialog__actions">
              <q-btn flat no-caps :label="$t('order.cancel')" v-close-popup />
              <q-btn
                type="submit"
                color="primary"
                unelevated
                no-caps
                :label="$t('order.hand_over')"
                :loading="shipping"
              />
            </q-card-actions>
          </q-form>
        </q-card>
      </q-dialog>

      <!-- Loyalty points dialog -->
      <q-dialog v-model="loyaltyDialog">
        <q-card class="app-dialog">
          <q-card-section class="app-dialog__head">
            <h2 class="app-dialog__title">{{ $t('order.loyalty_title') }}</h2>
            <p class="app-dialog__text">
              {{ $t('order.loyalty_balance') }}
              <span class="font-mono">{{ loyalty ? loyalty.points : '—' }}</span>
              <span v-if="loyalty"> ({{ money(Number(loyalty.credit_value)) }})</span>
            </p>
          </q-card-section>
          <q-form @submit.prevent="submitLoyalty">
            <q-card-section class="q-gutter-sm">
              <AppNotice v-if="loyaltyError" tone="error" dense>{{ loyaltyError }}</AppNotice>
              <q-input
                v-model="loyaltyPoints"
                type="number"
                step="1"
                :label="$t('order.loyalty_points')"
                :hint="$t('order.loyalty_points_hint')"
                outlined
                dense
                bottom-slots
                autofocus
              />
              <q-input
                v-model="loyaltyReason"
                :label="$t('order.reason')"
                outlined
                dense
                :rules="[(v: string) => !!v.trim() || $t('common.required')]"
              />
              <q-list v-if="loyalty?.entries?.length" dense bordered class="q-mt-sm">
                <q-item v-for="e in (loyalty.entries ?? []).slice(0, 5)" :key="e.id">
                  <q-item-section>
                    <q-item-label
                      >{{ LOYALTY_KIND_LABELS[e.kind] ?? e.kind }} · {{ e.reason }}</q-item-label
                    >
                    <q-item-label caption>{{ formatDateTime(e.created_at) }}</q-item-label>
                  </q-item-section>
                  <q-item-section side class="font-mono">{{ e.points }}</q-item-section>
                </q-item>
              </q-list>
            </q-card-section>
            <q-card-actions align="right" class="app-dialog__actions">
              <q-btn flat no-caps :label="$t('order.cancel')" v-close-popup />
              <q-btn
                type="submit"
                color="primary"
                unelevated
                no-caps
                :label="$t('common.save')"
                :loading="loyaltySaving"
              />
            </q-card-actions>
          </q-form>
        </q-card>
      </q-dialog>

      <!-- Store credit dialog -->
      <q-dialog v-model="creditDialog">
        <q-card class="app-dialog">
          <q-card-section class="app-dialog__head">
            <h2 class="app-dialog__title">{{ $t('order.credit_title') }}</h2>
            <p class="app-dialog__text">
              {{ $t('order.current_balance') }}
              <span class="font-mono">{{
                storeCredit ? money(Number(storeCredit.balance)) : '—'
              }}</span>{{ $t('order.negative') }}
            </p>
          </q-card-section>
          <q-form @submit.prevent="submitCredit">
            <q-card-section class="q-gutter-sm">
              <AppNotice v-if="creditError" tone="error" dense>{{ creditError }}</AppNotice>
              <q-input
                v-model="creditAmount"
                type="number"
                step="1"
                :label="$t('order.credit_amount', { currency: shopConfig.currency })"
                outlined
                dense
                autofocus
              />
              <q-input
                v-model="creditReason"
                :label="$t('order.reason')"
                outlined
                dense
                :rules="[(v: string) => !!v.trim() || $t('common.required')]"
              />
              <q-list v-if="storeCredit?.entries.length" dense bordered class="q-mt-sm">
                <q-item v-for="e in storeCredit.entries.slice(0, 5)" :key="e.id">
                  <q-item-section>
                    <q-item-label
                      >{{ STORE_CREDIT_KIND_LABELS[e.kind] ?? e.kind }} ·
                      {{ e.reason }}</q-item-label
                    >
                    <q-item-label caption>{{ formatDateTime(e.created_at) }}</q-item-label>
                  </q-item-section>
                  <q-item-section side class="font-mono">{{
                    money(Number(e.amount))
                  }}</q-item-section>
                </q-item>
              </q-list>
            </q-card-section>
            <q-card-actions align="right" class="app-dialog__actions">
              <q-btn flat no-caps :label="$t('order.cancel')" v-close-popup />
              <q-btn
                type="submit"
                color="primary"
                unelevated
                no-caps
                :label="$t('common.save')"
                :loading="creditSaving"
              />
            </q-card-actions>
          </q-form>
        </q-card>
      </q-dialog>

      <!-- Refund dialog -->
      <ReceiptDialog
        v-model="receiptDialog"
        :target="receiptTarget"
        :remaining="receiptRemaining"
        :default-method="receiptMethod"
        :title="receiptTitle"
        @done="onReceiptDone"
      />

      <q-dialog v-model="cancelReceiptDialog">
        <q-card class="app-dialog app-dialog--narrow">
          <q-card-section class="app-dialog__head">
            <h2 class="app-dialog__title">{{ $t('order.cancel_receipt_title') }}</h2>
            <p class="app-dialog__text">
              <span class="font-mono">{{
                cancelTarget ? money(Number(cancelTarget.amount)) : ''
              }}</span>
              {{ $t('order.cancel_receipt_hint') }}
            </p>
          </q-card-section>
          <q-card-section>
            <AppNotice v-if="cancelError" tone="error" dense class="q-mb-sm">{{
              cancelError
            }}</AppNotice>
            <q-input
              v-model="cancelReason"
              :label="$t('order.cancel_reason')"
              outlined
              dense
              autofocus
              maxlength="500"
            />
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn flat no-caps :label="$t('order.back')" v-close-popup />
            <q-btn
              color="negative"
              unelevated
              no-caps
              :label="$t('order.cancel_receipt')"
              :disable="!cancelReason.trim()"
              :loading="cancelling"
              @click="submitCancelReceipt"
            />
          </q-card-actions>
        </q-card>
      </q-dialog>

      <q-dialog v-model="refundDialog">
        <q-card class="app-dialog">
          <q-card-section class="app-dialog__head">
            <h2 class="app-dialog__title">{{ $t('order.refund_title') }}</h2>
            <p class="app-dialog__text">
              {{ $t('order.payment_amount') }}
              <span class="font-mono">{{ refundTarget ? money(refundTarget.amount) : '' }}</span>{{
                $t('order.refund_hint')
              }}
            </p>
          </q-card-section>
          <q-form @submit.prevent="submitRefund">
            <q-card-section class="q-gutter-sm">
              <AppNotice v-if="refundError" tone="error" dense>{{ refundError }}</AppNotice>
              <q-input
                v-model.number="refundAmount"
                :label="$t('order.refund_amount')"
                type="number"
                step="0.01"
                outlined
                dense
                clearable
              />
              <q-input
                v-model="refundReason"
                :label="$t('order.reason_opt')"
                type="textarea"
                autogrow
                outlined
                dense
              />
            </q-card-section>
            <q-card-actions align="right" class="app-dialog__actions">
              <q-btn flat no-caps :label="$t('order.cancel')" v-close-popup />
              <q-btn
                type="submit"
                color="negative"
                unelevated
                no-caps
                :label="$t('order.refund')"
                :loading="refunding"
              />
            </q-card-actions>
          </q-form>
        </q-card>
      </q-dialog>
    </div>
  </q-page>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { providerLabel } from '@/utils/payments';
import { computed, onMounted, ref } from 'vue';
import { useAccessStore } from '@/stores/access';
import { useRoute } from 'vue-router';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import { toneIcon } from '@app/ui/statusTone';
import { apiErrorStatus, formatDate, formatDateTime, formatMoney, formatPercent } from '@app/utils';
import { useShopConfigStore } from '@/stores/shopConfig';
import PageHeader from '@/components/PageHeader.vue';
import { useConfirm } from '@/composables/useConfirm';
import {
  getOrder,
  listOrderStatuses,
  orderStatusTone,
  orderStatusLabel,
  PAYMENT_KIND_LABELS,
  requestBalance,
  setOrderStatus,
  type AdminOrderDetail,
  type AdminOrderPaymentItem,
} from '@/api/orders';

// --- Deposit order: ask for (or re-send) the balance ---
const requestingBalance = ref(false);

// --- Store credit (« avoir-crédit ») of the customer ---
const storeCredit = ref<StoreCreditBalance | null>(null);
const creditDialog = ref(false);
const creditAmount = ref('');
const creditReason = ref('');
const creditSaving = ref(false);
const creditError = ref<string | null>(null);

async function loadStoreCredit() {
  if (!order.value) return;
  storeCredit.value = await getUserStoreCredit(order.value.user_id).catch(() => null);
}

function openCredit() {
  creditAmount.value = '';
  creditReason.value = '';
  creditError.value = null;
  creditDialog.value = true;
}

async function submitCredit() {
  if (!order.value) return;
  creditSaving.value = true;
  creditError.value = null;
  try {
    storeCredit.value = await grantStoreCredit(order.value.user_id, {
      amount: String(Number(creditAmount.value) || 0),
      reason: creditReason.value.trim(),
      order_id: order.value.order_id,
    });
    creditDialog.value = false;
    refundNotice.value = t('order.credit_saved', {
      amount: money(Number(storeCredit.value.balance)),
    });
  } catch (err) {
    creditError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    creditSaving.value = false;
  }
}
// --- Loyalty points of the customer (R8 / confort) ---
const loyalty = ref<LoyaltyAccount | null>(null);
const loyaltyDialog = ref(false);
const loyaltyPoints = ref('');
const loyaltyReason = ref('');
const loyaltySaving = ref(false);
const loyaltyError = ref<string | null>(null);

async function loadLoyalty() {
  if (!order.value) return;
  loyalty.value = await getUserLoyalty(order.value.user_id).catch(() => null);
}

function openLoyalty() {
  loyaltyPoints.value = '';
  loyaltyReason.value = '';
  loyaltyError.value = null;
  loyaltyDialog.value = true;
}

async function submitLoyalty() {
  if (!order.value) return;
  loyaltySaving.value = true;
  loyaltyError.value = null;
  try {
    loyalty.value = await adjustLoyalty(order.value.user_id, {
      points: Math.trunc(Number(loyaltyPoints.value) || 0),
      reason: loyaltyReason.value.trim(),
      order_id: order.value.order_id,
    });
    loyaltyDialog.value = false;
    refundNotice.value = t('order.loyalty_saved', { points: loyalty.value.points });
  } catch (err) {
    loyaltyError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    loyaltySaving.value = false;
  }
}

async function sendBalanceRequest() {
  if (!order.value) return;
  requestingBalance.value = true;
  error.value = null;
  try {
    const result = await requestBalance(order.value.order_id);
    order.value.balance_requested_at = new Date().toISOString();
    refundNotice.value = result.sent
      ? t('order.balance_sent', { amount: money(result.balance_amount) })
      : t('order.balance_no_mail');
  } catch (err) {
    error.value = extractApiError(err) ?? t('order.balance_failed');
  } finally {
    requestingBalance.value = false;
  }
}
import {
  cancelReceipt,
  capturePayment,
  confirmPendingRefunds,
  RECEIPT_METHOD_LABELS,
  refundPayment,
  type PaymentReceipt,
  type ReceiptMethod,
  type ReceiptResult,
} from '@/api/paymentValidations';
import ReceiptDialog from '@/components/ReceiptDialog.vue';
import PaymentDecisionActions from '@/components/PaymentDecisionActions.vue';
import {
  advanceTracking,
  cancelTracking,
  deliverTracking,
  getOrderJourney,
  listCarriers,
  shipTracking,
  type Carrier,
  type JourneyLeg,
} from '@/api/shipping';
import { extractApiError } from '@/api/errors';
import {
  listReturns,
  returnReasonLabel,
  returnStatusLabel,
  returnStatusTone,
  type AdminReturnListItem,
} from '@/api/returns';
import { canOpen } from '@/utils/staffAccess';
import { assignOrders, listDepartures, type Departure } from '@/api/departures';
import {
  LOYALTY_KIND_LABELS,
  adjustLoyalty,
  getUserLoyalty,
  type LoyaltyAccount,
} from '@/api/loyalty';
import {
  getUserStoreCredit,
  grantStoreCredit,
  STORE_CREDIT_KIND_LABELS,
  type StoreCreditBalance,
} from '@/api/storeCredit';

const { t } = useI18n();

// --- Order status (one order by hand; the departure handles the bulk case) ---
const statusNames = ref<string[]>([]);
const statusSaving = ref(false);
// Lot ROLE: a team member (service client, commercial) reads the order; the
// actions, costs and margins stay with the administrators (the API refuses
// them anyway).
const access = useAccessStore();
// Unknown rights (not read yet) count as closed.
/** The accountant (rôles fins, §4) collects, captures and refunds. */
const canCollect = computed(
  () => !!access.me && (access.me.is_superuser === true || access.me.staff_role === 'accountant'),
);
const canManage = computed(
  () => !!access.me && (!access.me.staff_role || access.me.is_superuser === true),
);

// Its return requests: whoever opens « Retours » while the module is on.
const orderReturns = ref<AdminReturnListItem[]>([]);
async function loadReturns() {
  const allowed = !!access.me && canOpen(access.me, '/returns') && shopConfig.moduleOn('returns');
  if (!allowed) return;
  orderReturns.value = await listReturns({ orderId: orderId.value, limit: 50 })
    .then((page) => page.data)
    .catch(() => []);
}

const statusOptions = computed(() =>
  statusNames.value.map((s) => ({ label: orderStatusLabel(s), value: s })),
);

const { askWithReason } = useConfirm();

async function changeStatus(status: string) {
  if (!order.value || status === order.value.status) return;
  // A status has effects (stock and coupon given back, an e-mail to the
  // customer): one click on the list did it (functional audit, November 2026).
  const cancelling = status === 'Cancelled';
  const reason = await askWithReason({
    title: t('order.status_confirm_title', { status: orderStatusLabel(status) }),
    message: cancelling ? t('order.status_confirm_cancel') : t('order.status_confirm'),
    okLabel: t('order.status_confirm_ok'),
    destructive: cancelling,
  });
  if (reason === null) return;
  statusSaving.value = true;
  error.value = null;
  try {
    await setOrderStatus(order.value.order_id, status, reason.trim() || undefined);
    order.value.status = status;
    // A status has effects (stock and coupon given back on cancel, payments
    // captured or released…): show the order as it is now (audit 2026-11).
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('order.status_failed');
  } finally {
    statusSaving.value = false;
  }
}

const route = useRoute();
const orderId = computed(() => String(route.params.id ?? ''));

const order = ref<AdminOrderDetail | null>(null);

// --- Grouped departure (attach / move / detach from the order itself) ---
const departures = ref<Departure[]>([]);
const departureSaving = ref(false);
const departureOptions = computed(() => [
  { label: t('order.no_departure'), value: null },
  ...departures.value.map((d) => ({
    label: `${d.name} (${formatDateTime(d.order_cutoff_at)})`,
    value: d.id,
  })),
]);

async function setDeparture(departureId: string | null) {
  if (!order.value) return;
  departureSaving.value = true;
  error.value = null;
  try {
    await assignOrders([order.value.order_id], departureId);
    order.value.grouped_departure_id = departureId;
  } catch (err) {
    error.value = extractApiError(err) ?? t('order.attach_failed');
  } finally {
    departureSaving.value = false;
  }
}
const loading = ref(false);
const error = ref<string | null>(null);

const shopConfig = useShopConfigStore();

/** Amount in the order's own currency, else the reference currency. */
function money(amount: number | string | null | undefined): string {
  return formatMoney(amount, order.value?.currency);
}

// --- Encaissements : versements, comptoir, annulation (R3-P2) ---
const receiptDialog = ref(false);
const receiptTarget = ref<{ paymentId: string } | { orderId: string } | null>(null);
const receiptRemaining = ref(0);
const receiptMethod = ref<ReceiptMethod>('cash');
const receiptTitle = ref('');

function methodForProvider(code: string | null): ReceiptMethod {
  if (code === 'manual_check') return 'check';
  if (code === 'manual_transfer') return 'transfer';
  return 'cash';
}

/** Approved, collected or rejected from the payments table (shared buttons). */
async function onDecisionDone(message: string) {
  refundNotice.value = message;
  await load();
}

function openCounterPayment() {
  if (!order.value) return;
  receiptTarget.value = { orderId: order.value.order_id };
  receiptRemaining.value = order.value.next_part_due ?? 0;
  const pending = order.value.payments.find((p) => p.accepts_receipts);
  receiptMethod.value = pending ? methodForProvider(pending.provider_code) : 'cash';
  receiptTitle.value = t('order.record_title');
  receiptDialog.value = true;
}

async function onReceiptDone(result: ReceiptResult) {
  refundNotice.value = result.payment_settled
    ? t('order.validated')
    : t('order.partial', { amount: money(Number(result.remaining_amount)) });
  await load();
}

function receiptCancellable(r: PaymentReceipt): boolean {
  return (
    r.is_active &&
    (order.value?.payments.some((p) => p.payment_id === r.payment_id && p.accepts_receipts) ??
      false)
  );
}

const cancelReceiptDialog = ref(false);
const cancelTarget = ref<PaymentReceipt | null>(null);
const cancelReason = ref('');
const cancelling = ref(false);
const cancelError = ref<string | null>(null);

function openCancelReceipt(r: PaymentReceipt) {
  cancelTarget.value = r;
  cancelReason.value = '';
  cancelError.value = null;
  cancelReceiptDialog.value = true;
}

async function submitCancelReceipt() {
  if (!cancelTarget.value) return;
  cancelling.value = true;
  cancelError.value = null;
  try {
    await cancelReceipt(cancelTarget.value.id, cancelReason.value.trim());
    cancelReceiptDialog.value = false;
    refundNotice.value = t('order.receipt_cancelled');
    await load();
  } catch (err) {
    cancelError.value = extractApiError(err) ?? t('order.cancel_failed');
  } finally {
    cancelling.value = false;
  }
}

async function load() {
  loading.value = true;
  error.value = null;
  try {
    order.value = await getOrder(orderId.value);
    if (canManage.value) {
      await loadStoreCredit();
      await loadLoyalty();
      departures.value = await listDepartures().catch(() => []);
    }
    statusNames.value = await listOrderStatuses().catch(() => []);
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    loading.value = false;
  }
  await Promise.all([loadJourney(), loadReturns()]);
}

// --- Transport (journey legs) ---
const journey = ref<JourneyLeg[]>([]);
/** The order is not paid: none of its parcels can leave. */
const journeyUnpaid = computed(() => journey.value.some((leg) => leg.order_unpaid));
const journeyLoading = ref(false);
const journeyError = ref<string | null>(null);
const journeyNotice = ref<string | null>(null);
const carriers = ref<Carrier[]>([]);

function prettifyMode(mode: string): string {
  return mode.replace(/[_-]+/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

async function loadJourney() {
  journeyLoading.value = true;
  journeyError.value = null;
  try {
    journey.value = await getOrderJourney(orderId.value);
  } catch (err) {
    // 404 = no tracked leg yet (an unpaid order, one placed before the
    // logistics phase): an empty table, not an error banner. Read from the
    // status, not the message: translated, « Aucun tronçon » became
    // « Commande introuvable » and the banner showed on every such order.
    journey.value = [];
    if (apiErrorStatus(err) !== 404) {
      journeyError.value = extractApiError(err) ?? t('order.journey_failed');
    }
  } finally {
    journeyLoading.value = false;
  }
}

const shipDialog = ref(false);
const shipTarget = ref<JourneyLeg | null>(null);
const shipRef = ref('');
const shipCarrierId = ref<string | null>(null);
const shipping = ref(false);
const shipError = ref<string | null>(null);

const carrierOptions = computed<{ label: string; value: string | null }[]>(() => [
  { label: t('order.internal_carrier'), value: null },
  ...carriers.value.map((c) => ({ label: c.name, value: c.id })),
]);

async function openShip(leg: JourneyLeg) {
  shipTarget.value = leg;
  shipRef.value = leg.tracking_ref ?? '';
  shipCarrierId.value = leg.carrier_id;
  shipError.value = null;
  shipDialog.value = true;
  if (carriers.value.length === 0) {
    try {
      carriers.value = await listCarriers();
    } catch {
      // The selector still offers « suivi interne ».
    }
  }
}

async function submitShip() {
  if (!shipTarget.value) return;
  shipping.value = true;
  shipError.value = null;
  try {
    await shipTracking(
      shipTarget.value.tracking_id,
      shipRef.value.trim() || null,
      shipCarrierId.value,
    );
    shipDialog.value = false;
    journeyNotice.value = t('order.handed_over');
    await loadJourney();
  } catch (err) {
    shipError.value = extractApiError(err) ?? t('order.ship_failed');
  } finally {
    shipping.value = false;
  }
}

async function advanceLeg(leg: JourneyLeg) {
  journeyError.value = null;
  try {
    const result = await advanceTracking(leg.tracking_id);
    journeyNotice.value = result.has_next
      ? t('shipping.next_leg_started')
      : t('shipping.journey_complete');
    await loadJourney();
  } catch (err) {
    journeyError.value = extractApiError(err) ?? t('order.progress_failed');
  }
}

async function deliverLeg(leg: JourneyLeg) {
  journeyError.value = null;
  try {
    await deliverTracking(leg.tracking_id);
    journeyNotice.value = t('order.delivered');
    // The last parcel delivered moves the order to « Delivered ».
    await load();
  } catch (err) {
    journeyError.value = extractApiError(err) ?? t('order.deliver_failed');
  }
}

async function cancelLeg(leg: JourneyLeg) {
  const reason = await askWithReason({
    title: t('shipping.cancel_shipment_title', { order: orderId.value.slice(0, 8) }),
    message: t('shipping.cancel_shipment_msg'),
    okLabel: t('shipping.cancel_shipment_ok'),
    destructive: true,
  });
  if (reason === null) return;
  journeyError.value = null;
  try {
    const cancelled = await cancelTracking(leg.tracking_id, reason.trim() || null);
    journeyNotice.value = cancelled
      ? t('shipping.shipment_cancelled')
      : t('shipping.already_cancelled');
    await loadJourney();
  } catch (err) {
    journeyError.value = extractApiError(err) ?? t('shipping.cancel_failed');
  }
}

// --- Refund ---
const refundDialog = ref(false);
const refundTarget = ref<AdminOrderPaymentItem | null>(null);
const refundAmount = ref<number | null>(null);
const refundReason = ref('');
const refunding = ref(false);
const refundError = ref<string | null>(null);
const refundNotice = ref<string | null>(null);

/**
 * Show the refund button only when the backend says so: the provider supports
 * an in-app refund (card / PayZen) and the payment is in a refundable state.
 * Manual / document payments are refunded out-of-band, so no button is shown.
 */
function canRefund(p: AdminOrderPaymentItem): boolean {
  return p.can_refund === true;
}

function openRefund(p: AdminOrderPaymentItem) {
  refundTarget.value = p;
  refundAmount.value = null;
  refundReason.value = '';
  refundError.value = null;
  refundDialog.value = true;
}

async function submitRefund() {
  if (!refundTarget.value) return;
  refunding.value = true;
  refundError.value = null;
  try {
    const amount =
      typeof refundAmount.value === 'number' && !Number.isNaN(refundAmount.value)
        ? refundAmount.value
        : null;
    const result = await refundPayment(refundTarget.value.payment_id, {
      amount,
      reason: refundReason.value.trim() || null,
    });
    refundDialog.value = false;
    refundNotice.value =
      result.refund.status === 'pending'
        ? t('order.refund_pending')
        : result.fully_refunded
          ? t('order.refunded_full')
          : t('order.refunded');
    await load();
  } catch (err) {
    refundError.value = extractApiError(err) ?? t('order.refund_failed');
  } finally {
    refunding.value = false;
  }
}

// --- Capture (deferred CB debit) ---
const capturingId = ref<string | null>(null);

/** Only authorised (not-yet-debited) card payments can be captured. */
function canCapture(p: AdminOrderPaymentItem): boolean {
  return p.status === 'Authorized';
}

async function captureRow(p: AdminOrderPaymentItem) {
  capturingId.value = p.payment_id;
  error.value = null;
  try {
    await capturePayment(p.payment_id);
    refundNotice.value = t('order.captured');
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('order.capture_failed');
  } finally {
    capturingId.value = null;
  }
}

// --- Refund done at the provider (PayZen back office): confirm it ---
const confirmingRefundId = ref<string | null>(null);

async function confirmRefundRow(p: AdminOrderPaymentItem) {
  confirmingRefundId.value = p.payment_id;
  error.value = null;
  try {
    await confirmPendingRefunds(p.payment_id);
    refundNotice.value = t('order.refund_confirmed');
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('order.refund_failed');
  } finally {
    confirmingRefundId.value = null;
  }
}

onMounted(load);
</script>

<style scoped lang="scss">
// Fiche commande : contenu principal à gauche, récapitulatif et client à droite.
// La place dépend du menu latéral (affiché dès 1024 px) : la colonne de
// droite suit la largeur disponible, pas celle de l'écran.
.order-layout-container {
  container-type: inline-size;
}

.order-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: 40px;
  align-items: start;

  @container (max-width: 879px) {
    grid-template-columns: minmax(0, 1fr);
  }
}

.order-main {
  min-width: 0;
}

.order-margin {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 10px;
  margin-top: 10px;
  font-size: 13px;

  strong {
    font-size: 15px;
    color: var(--n-ok);
  }

  strong.text-negative {
    color: var(--n-danger);
  }
}

.order-side {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.order-panel__head {
  margin-bottom: 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.order-panel__fields {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.order-panel__wrap {
  overflow-wrap: anywhere;
  white-space: pre-line;
}

.order-deposit {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid var(--n-line);
}

.order-deposit__caption {
  display: block;
  font-size: 12px;
  color: var(--n-ink-3);
}

// Tronçon en cours : repère discret dans le tableau de transport.
.leg--current > td {
  background: var(--n-tile);
}

.receipt--cancelled td {
  color: var(--n-ink-3);
  text-decoration: line-through;
  text-decoration-color: var(--n-line-2);
}

.receipt--cancelled td:last-child {
  text-decoration: none;
}

.order-receipts {
  margin-top: 24px;
}
</style>
