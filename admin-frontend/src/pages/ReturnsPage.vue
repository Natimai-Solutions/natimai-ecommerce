<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('returns.title')" :hint="$t('returns.hint')">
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

    <div class="admin-toolbar">
      <q-input
        v-model="search"
        :aria-label="$t('returns.search')"
        :placeholder="$t('returns.search')"
        dense
        outlined
        clearable
        debounce="300"
        style="min-width: 260px"
        data-testid="returns-search"
        @update:model-value="reload"
      >
        <template #prepend><q-icon name="ph:magnifying-glass" /></template>
      </q-input>
      <q-select
        v-model="statusFilter"
        :options="statusOptions"
        :label="$t('common.status')"
        emit-value
        map-options
        dense
        outlined
        clearable
        style="min-width: 180px"
        data-testid="returns-status-filter"
        @update:model-value="reload"
      />
      <q-select
        v-model="reasonFilter"
        :options="reasonOptions"
        :label="$t('returns.reason_label')"
        emit-value
        map-options
        dense
        outlined
        clearable
        style="min-width: 200px"
        data-testid="returns-reason-filter"
        @update:model-value="reload"
      />
      <q-space />
      <span class="text-subtle" data-testid="returns-count">
        {{ $t('returns.count', { n: count }) }}
      </span>
    </div>

    <AppNotice v-if="error" tone="error" class="q-mb-md">{{ error }}</AppNotice>

    <q-table
      :rows="rows"
      :columns="columns"
      row-key="id"
      :loading="loading"
      flat
      bordered
      v-model:pagination="pagination"
      :rows-per-page-options="[PAGE_SIZE]"
      class="returns-table"
      data-testid="returns-table"
      @request="onRequest"
      @row-click="(_evt: Event, row: AdminReturnListItem) => openDetail(row.id)"
    >
      <template #body-cell-number="props">
        <q-td :props="props" class="font-mono">{{ props.value }}</q-td>
      </template>
      <template #body-cell-order="props">
        <q-td :props="props">
          <router-link :to="`/orders/${props.row.order_id}`" class="font-mono" @click.stop>
            {{ props.row.order_number ?? props.row.order_id.slice(0, 8) }}
          </router-link>
        </q-td>
      </template>
      <template #body-cell-customer="props">
        <q-td :props="props">
          <div>{{ props.row.customer_name || props.row.customer_email }}</div>
          <div v-if="props.row.customer_name" class="text-caption text-subtle">
            {{ props.row.customer_email }}
          </div>
        </q-td>
      </template>
      <template #body-cell-status="props">
        <q-td :props="props">
          <StatusTag
            :label="returnStatusLabel(props.row.status)"
            :tone="returnStatusTone(props.row.status)"
            :icon="toneIcon(returnStatusTone(props.row.status))"
          />
        </q-td>
      </template>
      <template #body-cell-actions="props">
        <q-td :props="props" align="right">
          <q-btn
            flat
            dense
            no-caps
            icon="ph:arrow-right"
            :label="$t('returns.open')"
            :loading="openingId === props.row.id"
            :data-testid="`return-open-${props.row.number}`"
            @click.stop="openDetail(props.row.id)"
          />
        </q-td>
      </template>
      <template #no-data>
        <div class="full-width text-center text-subtle q-pa-md" data-testid="returns-empty">
          {{ hasFilters ? $t('returns.none_filtered') : $t('returns.none') }}
        </div>
      </template>
    </q-table>

    <!-- One return -->
    <!-- Opening a return rewrites the URL: the route change must not close it. -->
    <q-dialog v-model="dialog" no-route-dismiss>
      <q-card class="app-dialog app-dialog--xl" data-testid="return-detail">
        <template v-if="detail">
          <q-card-section class="app-dialog__head">
            <div class="return-head">
              <h2 class="app-dialog__title font-mono">{{ detail.number }}</h2>
              <StatusTag
                :label="returnStatusLabel(detail.status)"
                :tone="returnStatusTone(detail.status)"
                :icon="toneIcon(returnStatusTone(detail.status))"
                data-testid="return-status"
              />
            </div>
            <p class="app-dialog__text">
              {{ returnReasonLabel(detail.reason) }} —
              {{ $t('returns.requested_on', { date: formatDate(detail.requested_at) }) }}
            </p>
          </q-card-section>

          <q-card-section>
            <AppNotice v-if="notice" :tone="noticeTone" dense class="q-mb-md">{{
              notice
            }}</AppNotice>
            <AppNotice v-if="actionError" tone="error" dense class="q-mb-md">
              {{ actionError }}
            </AppNotice>

            <div class="return-actions q-mb-md" data-testid="return-actions">
              <q-btn
                v-if="can('accept')"
                color="primary"
                unelevated
                no-caps
                icon="ph:check-circle"
                :label="$t('returns.accept')"
                data-testid="return-accept"
                @click="openAction('accept')"
              />
              <q-btn
                v-if="can('reject')"
                outline
                no-caps
                icon="ph:x-circle"
                :label="$t('returns.reject')"
                data-testid="return-reject"
                @click="openAction('reject')"
              />
              <q-btn
                v-if="can('receive')"
                color="primary"
                unelevated
                no-caps
                icon="ph:package"
                :label="$t('returns.receive')"
                data-testid="return-receive"
                @click="openAction('receive')"
              />
              <q-btn
                v-if="can('close')"
                outline
                no-caps
                icon="ph:archive"
                :label="$t('returns.close_return')"
                data-testid="return-close"
                @click="openAction('close')"
              />
              <q-btn
                v-if="can('refund')"
                color="primary"
                unelevated
                no-caps
                icon="ph:arrow-counter-clockwise"
                :label="$t('returns.refund_action')"
                data-testid="return-refund"
                @click="openRefund"
              />
              <q-btn
                v-if="can('confirm_transfer')"
                color="primary"
                unelevated
                no-caps
                icon="ph:bank"
                :label="$t('returns.confirm_transfer')"
                data-testid="return-confirm-transfer"
                @click="openFollowUp('confirm_transfer')"
              />
              <q-btn
                v-if="can('confirm_refund')"
                outline
                no-caps
                icon="ph:check-circle"
                :label="$t('returns.confirm_refund')"
                data-testid="return-confirm-refund"
                @click="openFollowUp('confirm_refund')"
              />
              <q-btn
                v-if="can('retry_refund')"
                outline
                no-caps
                icon="ph:arrows-clockwise"
                :label="$t('returns.retry_refund')"
                data-testid="return-retry-refund"
                @click="openFollowUp('retry_refund')"
              />
              <span v-if="!detail.actions?.length" class="text-subtle">
                {{ noActionText }}
              </span>
            </div>

            <div class="return-grid">
              <dl class="admin-dl">
                <dt>{{ $t('returns.customer') }}</dt>
                <dd data-testid="return-customer">
                  {{ detail.customer_name || detail.customer_email }}
                  <span v-if="detail.customer_name" class="text-subtle">
                    — {{ detail.customer_email }}
                  </span>
                </dd>
                <dt>{{ $t('returns.order') }}</dt>
                <dd>
                  <router-link
                    :to="`/orders/${detail.order_id}`"
                    class="font-mono"
                    data-testid="return-order-link"
                  >
                    {{ detail.order_number ?? detail.order_id.slice(0, 8) }}
                  </router-link>
                  <span v-if="detail.order_status" class="text-subtle">
                    — {{ orderStatusLabel(detail.order_status) }}
                  </span>
                </dd>
                <dt>{{ $t('returns.shipping_paid_by') }}</dt>
                <dd>
                  {{
                    detail.return_shipping_paid_by === 'customer'
                      ? $t('returns.paid_by_customer')
                      : $t('returns.paid_by_shop')
                  }}
                </dd>
                <template v-if="detail.comment">
                  <dt>{{ $t('returns.comment') }}</dt>
                  <dd class="pre-line" data-testid="return-comment">{{ detail.comment }}</dd>
                </template>
                <template v-if="detail.iban_masked">
                  <dt>{{ $t('returns.iban') }}</dt>
                  <dd data-testid="return-iban">
                    <span class="font-mono">{{ detail.iban_masked }}</span>
                    <span v-if="detail.iban_holder"> — {{ detail.iban_holder }}</span>
                  </dd>
                </template>
                <template v-else-if="detail.iban_erased_at">
                  <dt>{{ $t('returns.iban') }}</dt>
                  <dd class="text-subtle" data-testid="return-iban-erased">
                    {{ $t('returns.iban_erased', { date: formatDate(detail.iban_erased_at) }) }}
                  </dd>
                </template>
              </dl>

              <div>
                <h3 class="admin-subtitle">{{ $t('returns.timeline') }}</h3>
                <ol class="return-timeline" data-testid="return-timeline">
                  <li v-for="step in timeline" :key="step.key" :class="{ 'is-done': step.at }">
                    <strong>{{ step.label }}</strong>
                    <span v-if="step.at" class="text-subtle">
                      {{ formatDate(step.at) }}
                      <template v-if="step.by"> — {{ step.by }}</template>
                    </span>
                    <span v-else class="text-subtle">—</span>
                  </li>
                </ol>
              </div>
            </div>

            <AppNotice
              v-if="detail.decision_message"
              tone="info"
              dense
              class="q-mt-md"
              data-testid="return-decision-message"
            >
              {{ $t('returns.decision_message', { text: detail.decision_message }) }}
            </AppNotice>
            <AppNotice
              v-if="detail.rejection_reason"
              tone="warning"
              dense
              class="q-mt-md"
              data-testid="return-rejection-reason"
            >
              {{ $t('returns.rejection_reason', { text: detail.rejection_reason }) }}
            </AppNotice>
            <AppNotice
              v-if="detail.closing_note"
              tone="info"
              dense
              class="q-mt-md"
              data-testid="return-closing-note"
            >
              {{ $t('returns.closing_note', { text: detail.closing_note }) }}
            </AppNotice>

            <h3 class="admin-subtitle q-mt-lg">
              {{ $t('returns.lines') }}
              <span class="text-muted text-weight-regular">
                {{ $t('returns.n_units', { n: detail.units }) }}
              </span>
            </h3>
            <q-markup-table flat bordered dense class="return-lines" data-testid="return-lines">
              <thead>
                <tr>
                  <th class="text-left">{{ $t('returns.col_product') }}</th>
                  <th class="text-right">{{ $t('returns.col_bought') }}</th>
                  <th class="text-right">{{ $t('returns.col_requested') }}</th>
                  <th class="text-right">{{ $t('returns.col_unit_price') }}</th>
                  <th class="text-right">{{ $t('returns.col_received') }}</th>
                  <th class="text-left">{{ $t('returns.col_condition') }}</th>
                  <template v-if="refundAsked">
                    <th class="text-right">{{ $t('returns.refund_col_deduction') }}</th>
                    <th class="text-right">{{ $t('returns.refund_col_amount') }}</th>
                  </template>
                </tr>
              </thead>
              <tbody>
                <tr v-for="line in detail.lines ?? []" :key="line.order_line_id">
                  <td>
                    <div>{{ line.product_name }}</div>
                    <div v-if="line.sku" class="text-caption text-subtle font-mono">
                      {{ line.sku }}
                    </div>
                    <div
                      v-if="line.serial_numbers?.length"
                      class="text-caption text-subtle font-mono"
                    >
                      {{ $t('returns.serials', { list: line.serial_numbers.join(', ') }) }}
                    </div>
                  </td>
                  <td class="text-right font-mono">{{ line.quantity_bought }}</td>
                  <td class="text-right font-mono">{{ line.quantity }}</td>
                  <td class="text-right font-mono">
                    {{ formatAmount(String(netUnitPrice(line))) }}
                    <div
                      v-if="netUnitPrice(line) !== Number(line.unit_price)"
                      class="text-caption text-subtle"
                      data-testid="return-line-gross-price"
                    >
                      {{
                        $t('returns.unit_price_before_discount', {
                          amount: formatAmount(line.unit_price),
                        })
                      }}
                    </div>
                  </td>
                  <td class="text-right font-mono">{{ line.received_quantity ?? '—' }}</td>
                  <td>{{ line.condition ? returnConditionLabel(line.condition) : '—' }}</td>
                  <template v-if="refundAsked">
                    <td class="text-right font-mono">
                      {{
                        Number(line.deduction_amount ?? 0) > 0
                          ? formatAmount(line.deduction_amount ?? '0')
                          : '—'
                      }}
                    </td>
                    <td class="text-right font-mono">
                      {{ line.refund_amount != null ? formatAmount(line.refund_amount) : '—' }}
                    </td>
                  </template>
                </tr>
              </tbody>
            </q-markup-table>

            <template v-if="refundAsked">
              <h3 class="admin-subtitle q-mt-lg">{{ $t('returns.refund_section') }}</h3>
              <div class="return-grid" data-testid="return-refund-summary">
                <dl class="admin-dl">
                  <dt>{{ $t('returns.refund_sum_lines') }}</dt>
                  <dd class="font-mono">{{ formatAmount(detail.lines_amount ?? '0') }}</dd>
                  <template v-if="Number(detail.deduction_amount ?? 0) > 0">
                    <dt>{{ $t('returns.refund_sum_deduction') }}</dt>
                    <dd class="font-mono">− {{ formatAmount(detail.deduction_amount ?? '0') }}</dd>
                    <dt>{{ $t('returns.refund_reason') }}</dt>
                    <dd class="pre-line" data-testid="return-deduction-reason">
                      {{ detail.deduction_reason }}
                    </dd>
                  </template>
                  <template v-if="Number(detail.fees_amount ?? 0) > 0">
                    <dt>{{ $t('returns.refund_sum_fees') }}</dt>
                    <dd class="font-mono">{{ formatAmount(detail.fees_amount ?? '0') }}</dd>
                  </template>
                  <template v-if="Number(detail.return_shipping_amount ?? 0) > 0">
                    <dt>{{ $t('returns.refund_sum_return_shipping') }}</dt>
                    <dd class="font-mono">
                      {{ formatAmount(detail.return_shipping_amount ?? '0') }}
                    </dd>
                  </template>
                  <template v-if="Number(detail.postage_wallet_amount ?? 0) > 0">
                    <dt>{{ $t('returns.refund_sum_postage_wallet') }}</dt>
                    <dd class="font-mono" data-testid="return-postage-wallet">
                      {{ formatAmount(detail.postage_wallet_amount ?? '0') }}
                    </dd>
                  </template>
                  <dt>{{ $t('returns.refund_paid') }}</dt>
                  <dd class="font-mono text-weight-medium" data-testid="return-refund-amount">
                    {{ formatAmount(detail.refund_amount ?? '0') }}
                  </dd>
                  <template v-if="Number(detail.outstanding_amount ?? 0) > 0">
                    <dt>{{ $t('returns.refund_outstanding') }}</dt>
                    <dd class="font-mono" data-testid="return-refund-outstanding">
                      {{ formatAmount(detail.outstanding_amount ?? '0') }}
                    </dd>
                  </template>
                </dl>
                <div>
                  <span class="text-caption text-subtle">{{ $t('returns.credit_note') }}</span>
                  <div class="q-mt-xs">
                    <q-btn
                      v-if="detail.credit_note && canReadCreditNotes"
                      flat
                      dense
                      no-caps
                      icon="ph:file-pdf"
                      :label="
                        $t('returns.credit_note_download', {
                          number: detail.credit_note.credit_note_number,
                        })
                      "
                      :loading="downloadingNote"
                      data-testid="return-credit-note"
                      @click="downloadNote"
                    />
                    <span
                      v-else-if="detail.credit_note"
                      class="font-mono"
                      data-testid="return-credit-note-number"
                    >
                      {{ detail.credit_note.credit_note_number }}
                    </span>
                    <span v-else class="text-subtle" data-testid="return-credit-note-waiting">
                      {{ $t('returns.credit_note_waiting') }}
                    </span>
                  </div>
                </div>
              </div>

              <template v-if="detail.refunds?.length">
                <h4 class="admin-subtitle q-mt-md">{{ $t('returns.refund_operations') }}</h4>
                <q-markup-table flat bordered dense data-testid="return-refunds">
                  <thead>
                    <tr>
                      <th class="text-left">{{ $t('returns.refund_col_payment') }}</th>
                      <th class="text-left">{{ $t('returns.refund_col_kind') }}</th>
                      <th class="text-right">{{ $t('returns.refund_col_amount') }}</th>
                      <th class="text-left">{{ $t('returns.refund_col_status') }}</th>
                      <th class="text-left">{{ $t('returns.refund_col_date') }}</th>
                      <th v-if="can('mark_refund_failed')" class="text-right">
                        {{ $t('returns.refund_col_actions') }}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="refund in detail.refunds" :key="refund.id">
                      <td>{{ providerLabel(refund.provider_code) }}</td>
                      <td>{{ refundKindLabel(refund.kind) }}</td>
                      <td class="text-right font-mono">{{ formatAmount(refund.amount) }}</td>
                      <td>
                        <StatusTag
                          :label="refundStatusLabel(refund.status)"
                          :tone="refundStatusTone(refund.status)"
                          :icon="toneIcon(refundStatusTone(refund.status))"
                        />
                      </td>
                      <td>{{ formatDate(refund.processed_at ?? refund.created_at) }}</td>
                      <td v-if="can('mark_refund_failed')" class="text-right">
                        <q-btn
                          v-if="refund.status === 'pending'"
                          flat
                          dense
                          no-caps
                          icon="ph:x-circle"
                          :label="$t('returns.mark_refund_failed')"
                          :data-testid="`return-refund-mark-failed-${refund.id}`"
                          @click="openFollowUp('mark_refund_failed', refund)"
                        />
                      </td>
                    </tr>
                  </tbody>
                </q-markup-table>
              </template>
            </template>

            <template v-if="detail.photos?.length">
              <h3 class="admin-subtitle q-mt-lg">{{ $t('returns.photos') }}</h3>
              <div class="return-photos" data-testid="return-photos">
                <button
                  v-for="photo in detail.photos"
                  :key="photo.id"
                  type="button"
                  class="return-photo"
                  :title="$t('returns.download_photo', { name: photo.filename })"
                  :aria-label="$t('returns.download_photo', { name: photo.filename })"
                  :data-testid="`return-photo-${photo.id}`"
                  @click="downloadPhoto(photo)"
                >
                  <img v-if="thumbs[photo.id]" :src="thumbs[photo.id]" :alt="photo.filename" />
                  <q-icon v-else name="ph:file" size="28px" />
                  <span class="return-photo__name">{{ photo.filename }}</span>
                </button>
              </div>
            </template>

            <q-expansion-item
              v-if="detail.declaration_text"
              dense
              icon="ph:note"
              :label="$t('returns.declaration')"
              :caption="
                detail.declared_at
                  ? $t('returns.declared_on', {
                      date: formatDate(detail.declared_at),
                      version: detail.declaration_version ?? '',
                    })
                  : undefined
              "
              class="q-mt-lg"
              data-testid="return-declaration"
            >
              <div class="pre-line q-pa-sm">{{ detail.declaration_text }}</div>
            </q-expansion-item>

            <h3 class="admin-subtitle q-mt-lg">{{ $t('returns.staff_note') }}</h3>
            <q-input
              v-model="staffNote"
              type="textarea"
              autogrow
              outlined
              dense
              :label="$t('returns.staff_note_hint')"
              :maxlength="4000"
              data-testid="return-staff-note"
            />
            <div class="row justify-end q-mt-sm">
              <q-btn
                flat
                no-caps
                :label="$t('returns.save_note')"
                :loading="savingNote"
                :disable="(staffNote ?? '') === (detail.staff_note ?? '')"
                data-testid="return-save-note"
                @click="saveNote"
              />
            </div>
          </q-card-section>
        </template>

        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn flat no-caps :label="$t('common.close')" @click="dialog = false" />
        </q-card-actions>
      </q-card>
    </q-dialog>

    <!-- Accept / reject / receive / close -->
    <q-dialog v-model="actionDialog" persistent>
      <q-card
        class="app-dialog"
        :class="{ 'app-dialog--wide': action === 'receive' }"
        data-testid="return-action-dialog"
      >
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">{{ actionTitle }}</h2>
          <p class="app-dialog__text">{{ actionHint }}</p>
        </q-card-section>

        <q-card-section v-if="detail">
          <AppNotice v-if="formError" tone="error" dense class="q-mb-md">{{ formError }}</AppNotice>

          <q-input
            v-if="action === 'accept'"
            v-model="message"
            type="textarea"
            autogrow
            outlined
            dense
            :maxlength="2000"
            :label="$t('returns.accept_message')"
            data-testid="return-accept-message"
          />

          <q-input
            v-else-if="action === 'reject'"
            v-model="message"
            type="textarea"
            autogrow
            outlined
            dense
            :maxlength="2000"
            :label="$t('returns.reject_reason')"
            :rules="[(v: string) => (v ?? '').trim().length >= 3 || $t('returns.reason_required')]"
            data-testid="return-reject-reason"
          />

          <q-input
            v-else-if="action === 'close'"
            v-model="message"
            type="textarea"
            autogrow
            outlined
            dense
            :maxlength="2000"
            :label="$t('returns.close_note')"
            data-testid="return-close-note"
          />

          <template v-else-if="action === 'receive'">
            <AppNotice tone="info" dense class="q-mb-md">
              {{ $t('returns.receive_where') }}
            </AppNotice>
            <div
              v-for="(line, index) in receiveLines"
              :key="line.order_line_id"
              class="receive-line"
              :data-testid="`receive-line-${index}`"
            >
              <div class="receive-line__product">
                <strong>{{ line.product_name }}</strong>
                <span class="text-caption text-subtle">
                  {{ $t('returns.receive_expected', { n: line.requested }) }}
                </span>
              </div>
              <q-input
                v-model.number="line.received_quantity"
                type="number"
                :min="0"
                :max="line.requested"
                outlined
                dense
                :label="$t('returns.col_received')"
                class="receive-line__qty"
                :data-testid="`receive-qty-${index}`"
              />
              <q-select
                v-model="line.condition"
                :options="conditionOptions"
                emit-value
                map-options
                outlined
                dense
                :disable="!line.received_quantity"
                :label="$t('returns.col_condition')"
                class="receive-line__condition"
                :data-testid="`receive-condition-${index}`"
              />
              <div class="receive-line__where text-caption" :data-testid="`receive-where-${index}`">
                {{ destination(line) }}
              </div>
            </div>
          </template>
        </q-card-section>

        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn
            flat
            no-caps
            :label="$t('common.cancel')"
            :disable="submitting"
            @click="actionDialog = false"
          />
          <q-btn
            color="primary"
            unelevated
            no-caps
            :label="$t('common.confirm')"
            :loading="submitting"
            :disable="!formValid"
            data-testid="return-action-confirm"
            @click="submitAction"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>

    <!-- Refund a received return -->
    <q-dialog v-model="refundDialog" persistent>
      <q-card class="app-dialog app-dialog--xl" data-testid="return-refund-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">
            {{ $t('returns.refund_title', { number: detail?.number ?? '' }) }}
          </h2>
          <p class="app-dialog__text">{{ $t('returns.refund_hint') }}</p>
        </q-card-section>

        <q-card-section>
          <AppNotice v-if="refundError" tone="error" dense class="q-mb-md">
            {{ refundError }}
          </AppNotice>
          <div v-if="proposalLoading" class="text-subtle" data-testid="refund-loading">
            {{ $t('returns.refund_loading') }}
          </div>
          <template v-else-if="proposal && preview">
            <AppNotice
              v-for="code in proposal.blockers"
              :key="code"
              tone="warning"
              dense
              class="q-mb-sm"
              :data-testid="`refund-blocker-${code}`"
            >
              {{ codeText(code) }}
            </AppNotice>
            <AppNotice v-if="proposal.balance_given_up" tone="info" dense class="q-mb-sm">
              {{ $t('returns.refund_balance_given_up') }}
            </AppNotice>
            <AppNotice v-if="Number(proposal.other_refunds) > 0" tone="info" dense class="q-mb-sm">
              {{ $t('returns.refund_other_refunds', { amount: money(proposal.other_refunds) }) }}
            </AppNotice>

            <q-markup-table flat bordered dense class="q-mb-md" data-testid="refund-lines">
              <thead>
                <tr>
                  <th class="text-left">{{ $t('returns.refund_col_product') }}</th>
                  <th class="text-right">{{ $t('returns.refund_col_received') }}</th>
                  <th class="text-left">{{ $t('returns.refund_col_condition') }}</th>
                  <th class="text-right">{{ $t('returns.refund_col_rate') }}</th>
                  <th class="text-right">{{ $t('returns.refund_col_amount') }}</th>
                  <th class="text-right">{{ $t('returns.refund_col_deduction') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="(line, index) in proposal.lines"
                  :key="line.order_line_id"
                  :data-testid="`refund-line-${index}`"
                >
                  <td>
                    <div>{{ line.product_name }}</div>
                    <div v-if="line.source === 'order'" class="text-caption text-subtle">
                      {{ $t('returns.refund_source_order') }}
                    </div>
                  </td>
                  <td class="text-right font-mono">
                    {{ line.received_quantity }} / {{ line.quantity_bought }}
                  </td>
                  <td>{{ line.condition ? returnConditionLabel(line.condition) : '—' }}</td>
                  <td class="text-right font-mono">{{ ratePct(line.tax_rate_pct) }}</td>
                  <td class="text-right font-mono">{{ money(line.amount) }}</td>
                  <td class="refund-deduction">
                    <q-input
                      v-if="Number(line.amount) > 0"
                      v-model="refundForm.deductions[line.order_line_id]"
                      type="number"
                      :min="0"
                      :max="Number(line.amount)"
                      :step="decimals > 0 ? 1 / 10 ** decimals : 1"
                      outlined
                      dense
                      hide-bottom-space
                      :aria-label="$t('returns.refund_col_deduction')"
                      :error="lineInvalid(line.order_line_id)"
                      :error-message="codeText('return.refund.deduction_invalid')"
                      :data-testid="`refund-deduction-${index}`"
                    />
                  </td>
                </tr>
              </tbody>
            </q-markup-table>

            <q-input
              v-if="preview.deduction > 0"
              v-model="refundForm.deductionReason"
              type="textarea"
              autogrow
              outlined
              dense
              :maxlength="1000"
              :label="$t('returns.refund_deduction_reason')"
              class="q-mb-md"
              data-testid="refund-deduction-reason"
            />

            <div v-if="Number(proposal.fees_available) > 0" class="q-mb-md">
              <q-checkbox
                v-model="refundForm.includeFees"
                :label="$t('returns.refund_fees', { amount: money(proposal.fees_available) })"
                data-testid="refund-include-fees"
              />
              <div class="text-caption text-subtle q-ml-lg">
                {{
                  proposal.fees_default
                    ? $t('returns.refund_fees_default')
                    : $t('returns.refund_fees_manual')
                }}
              </div>
            </div>

            <q-input
              v-if="proposal.return_shipping_allowed"
              v-model="refundForm.returnShipping"
              type="number"
              :min="0"
              :step="decimals > 0 ? 1 / 10 ** decimals : 1"
              outlined
              dense
              :label="$t('returns.refund_return_shipping')"
              :hint="$t('returns.refund_return_shipping_hint')"
              class="q-mb-md refund-shipping"
              data-testid="refund-return-shipping"
            />

            <div class="return-grid">
              <dl class="admin-dl" data-testid="refund-summary">
                <dt>{{ $t('returns.refund_sum_lines') }}</dt>
                <dd class="font-mono">{{ money(proposal.lines_amount) }}</dd>
                <template v-if="preview.deduction > 0">
                  <dt>{{ $t('returns.refund_sum_deduction') }}</dt>
                  <dd class="font-mono">− {{ moneyMinor(preview.deduction) }}</dd>
                </template>
                <template v-if="preview.fees > 0">
                  <dt>{{ $t('returns.refund_sum_fees') }}</dt>
                  <dd class="font-mono">{{ moneyMinor(preview.fees) }}</dd>
                </template>
                <template v-if="!proposal.balance_given_up">
                  <dt>{{ $t('returns.refund_sum_credited') }}</dt>
                  <dd class="font-mono">{{ moneyMinor(preview.credited) }}</dd>
                </template>
                <template v-if="preview.returnShipping > 0">
                  <dt>{{ $t('returns.refund_sum_return_shipping') }}</dt>
                  <dd class="font-mono">{{ moneyMinor(preview.returnShipping) }}</dd>
                </template>
                <template v-if="preview.postageToWallet > 0">
                  <dt>{{ $t('returns.refund_sum_postage_wallet') }}</dt>
                  <dd class="font-mono" data-testid="refund-postage-wallet">
                    {{ moneyMinor(preview.postageToWallet) }}
                  </dd>
                </template>
                <dt>{{ $t('returns.refund_sum_total') }}</dt>
                <dd class="font-mono text-weight-medium" data-testid="refund-total">
                  {{ moneyMinor(preview.total) }}
                </dd>
              </dl>
              <div>
                <span class="text-caption text-subtle">{{ $t('returns.refund_allocation') }}</span>
                <ul class="refund-allocation" data-testid="refund-allocation">
                  <li v-for="plan in preview.allocation" :key="plan.payment_id">
                    <span>
                      {{ providerLabel(plan.provider_code) }}
                      <span class="text-subtle">— {{ refundKindLabel(plan.kind) }}</span>
                    </span>
                    <span class="font-mono">{{ moneyMinor(plan.amount) }}</span>
                  </li>
                </ul>
              </div>
            </div>

            <AppNotice
              v-if="preview.usesManual"
              tone="info"
              dense
              class="q-mt-md"
              data-testid="refund-manual-notice"
            >
              {{ $t('returns.refund_manual_notice') }}
            </AppNotice>
            <AppNotice
              v-if="preview.allocation.some((plan) => plan.kind === 'store_credit')"
              tone="info"
              dense
              class="q-mt-sm"
            >
              {{ $t('returns.refund_store_credit_notice') }}
            </AppNotice>
            <AppNotice v-if="preview.postageToWallet > 0" tone="info" dense class="q-mt-sm">
              {{ $t('returns.refund_postage_wallet_notice') }}
            </AppNotice>
            <AppNotice
              v-for="issue in formIssues"
              :key="issue.code"
              tone="warning"
              dense
              class="q-mt-sm"
              :data-testid="`refund-issue-${issue.code}`"
            >
              {{ codeText(issue.code, issue.details) }}
            </AppNotice>
          </template>
        </q-card-section>

        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn
            flat
            no-caps
            :label="$t('common.cancel')"
            :disable="refunding"
            @click="refundDialog = false"
          />
          <q-btn
            color="primary"
            unelevated
            no-caps
            :label="
              preview
                ? $t('returns.refund_confirm', { amount: moneyMinor(preview.total) })
                : $t('returns.refund_action')
            "
            :loading="refunding"
            :disable="!canRefund"
            data-testid="refund-confirm"
            @click="submitRefund"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>

    <!-- Retry / confirm a refund / confirm the transfer -->
    <q-dialog v-model="followDialog" persistent>
      <q-card class="app-dialog" data-testid="return-follow-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">{{ followTitle }}</h2>
          <p class="app-dialog__text">{{ followHint }}</p>
        </q-card-section>

        <q-card-section v-if="detail">
          <AppNotice v-if="followError" tone="error" dense class="q-mb-md">
            {{ followError }}
          </AppNotice>
          <q-option-group
            v-if="followKind === 'retry_refund'"
            v-model="retryMethod"
            :options="retryMethodOptions"
            type="radio"
            dense
            :aria-label="$t('returns.retry_method')"
            data-testid="retry-method"
          />
          <template v-if="followKind === 'confirm_transfer'">
            <dl class="admin-dl q-mb-md">
              <dt>{{ $t('returns.transfer_amount') }}</dt>
              <dd class="font-mono" data-testid="transfer-amount">
                {{ moneyMinor(pendingManual) }}
              </dd>
              <template v-if="iban">
                <dt>{{ $t('returns.iban') }}</dt>
                <dd class="font-mono" data-testid="transfer-iban">{{ iban.iban }}</dd>
                <template v-if="iban.holder">
                  <dt>{{ $t('returns.iban_holder') }}</dt>
                  <dd data-testid="transfer-holder">{{ iban.holder }}</dd>
                </template>
              </template>
              <template v-else-if="detail.iban_masked">
                <dt>{{ $t('returns.iban') }}</dt>
                <dd>
                  <span class="font-mono">{{ detail.iban_masked }}</span>
                  <span v-if="detail.iban_holder"> — {{ detail.iban_holder }}</span>
                </dd>
              </template>
            </dl>
            <div v-if="!iban && can('reveal_iban')" class="q-mb-md">
              <q-btn
                outline
                no-caps
                icon="ph:eye"
                :label="$t('returns.show_iban')"
                :loading="revealing"
                data-testid="transfer-show-iban"
                @click="showIban"
              />
              <div class="text-caption text-subtle q-mt-xs">
                {{ $t('returns.iban_audited') }}
              </div>
            </div>
            <q-input
              v-model="transferReference"
              outlined
              dense
              :maxlength="200"
              :label="$t('returns.transfer_reference')"
              data-testid="transfer-reference"
            />
          </template>
        </q-card-section>

        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn
            flat
            no-caps
            :label="$t('common.cancel')"
            :disable="following"
            @click="followDialog = false"
          />
          <q-btn
            color="primary"
            unelevated
            no-caps
            :label="$t('common.confirm')"
            :loading="following"
            data-testid="return-follow-confirm"
            @click="submitFollowUp"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>
  </q-page>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useQuasar, type QTableColumn, type QTableProps } from 'quasar';
import { useRoute, useRouter } from 'vue-router';
import { apiErrorText, decimalsOf, formatMoney, intlLocale } from '@app/utils';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import { toneIcon } from '@app/ui/statusTone';

import PageHeader from '@/components/PageHeader.vue';
import { downloadCreditNotePdf } from '@/api/creditNotes';
import { extractApiError } from '@/api/errors';
import { orderStatusLabel } from '@/api/orders';
import {
  RETURN_CONDITIONS,
  RETURN_REASONS,
  RETURN_STATUSES,
  acceptReturn,
  closeReturn,
  confirmReturnRefunds,
  confirmReturnTransfer,
  fetchReturnPhoto,
  markReturnRefundFailed,
  getRefundProposal,
  getReturn,
  listReturns,
  receiveReturn,
  refundKindLabel,
  refundReturn,
  refundStatusLabel,
  refundStatusTone,
  rejectReturn,
  retryReturnRefund,
  revealReturnIban,
  returnConditionLabel,
  returnReasonLabel,
  returnStatusLabel,
  returnStatusTone,
  updateReturnNote,
  type AdminRefundProposal,
  type AdminReturnDetail,
  type AdminReturnLine,
  type AdminReturnRefund,
  type AdminReturnListItem,
  type AdminReturnPhoto,
  type ReturnAction,
  type ReturnCondition,
  type ReturnIban,
  type ReturnReason,
  type ReturnStatus,
  type RetryRefundMethod,
} from '@/api/returns';
import { currentLocale } from '@/i18n/global';
import { useAccessStore } from '@/stores/access';
import { useReturnsPendingStore } from '@/stores/returnsPending';
import { useShopConfigStore } from '@/stores/shopConfig';
import { providerLabel } from '@/utils/payments';
import { canOpen } from '@/utils/staffAccess';
import {
  pendingAmount,
  previewRefund,
  refundBody,
  toMinor,
  type RefundFormValues,
} from '@/utils/returnRefund';

const { t } = useI18n();
const $q = useQuasar();
const route = useRoute();
const router = useRouter();
const access = useAccessStore();
// The credit note's PDF is the accountant's (the API answers 403 otherwise):
// the others see its number only.
const canReadCreditNotes = computed(() => !!access.me && canOpen(access.me, '/credit-notes'));
const pending = useReturnsPendingStore();
const shopConfig = useShopConfigStore();

const PAGE_SIZE = 50;

// --- List ---------------------------------------------------------------------

const rows = ref<AdminReturnListItem[]>([]);
const count = ref(0);
const loading = ref(false);
const error = ref<string | null>(null);
const search = ref<string | null>(null);
const initialStatus = route.query.status;
const statusFilter = ref<ReturnStatus | null>(
  typeof initialStatus === 'string' &&
    (RETURN_STATUSES as readonly string[]).includes(initialStatus)
    ? (initialStatus as ReturnStatus)
    : null,
);
const reasonFilter = ref<ReturnReason | null>(null);
const pagination = ref({ page: 1, rowsPerPage: PAGE_SIZE, rowsNumber: 0 });

const hasFilters = computed(() => !!(search.value || statusFilter.value || reasonFilter.value));

const statusOptions = computed(() =>
  RETURN_STATUSES.map((value) => ({ value, label: returnStatusLabel(value) })),
);
const reasonOptions = computed(() =>
  RETURN_REASONS.map((value) => ({ value, label: returnReasonLabel(value) })),
);
const conditionOptions = computed(() =>
  RETURN_CONDITIONS.map((value) => ({ value, label: returnConditionLabel(value) })),
);

function formatDate(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleString(intlLocale()) : '—';
}

const columns = computed<QTableColumn<AdminReturnListItem>[]>(() => [
  { name: 'number', label: t('returns.col_number'), field: 'number', align: 'left' },
  { name: 'order', label: t('returns.col_order'), field: 'order_number', align: 'left' },
  { name: 'customer', label: t('returns.col_customer'), field: 'customer_email', align: 'left' },
  {
    name: 'reason',
    label: t('returns.reason_label'),
    field: 'reason',
    align: 'left',
    format: (v: string) => returnReasonLabel(v),
  },
  { name: 'status', label: t('common.status'), field: 'status', align: 'left' },
  { name: 'units', label: t('returns.col_units'), field: 'units', align: 'right' },
  {
    name: 'requested_at',
    label: t('returns.col_requested_at'),
    field: 'requested_at',
    align: 'left',
    format: (v: string) => formatDate(v),
  },
  {
    name: 'decided_at',
    label: t('returns.col_decided_at'),
    field: 'decided_at',
    align: 'left',
    format: (v: string | null) => formatDate(v),
    // Only on wide screens: the timeline of the detail carries it.
    classes: 'gt-md',
    headerClasses: 'gt-md',
  },
  {
    name: 'received_at',
    label: t('returns.col_received_at'),
    field: 'received_at',
    align: 'left',
    format: (v: string | null) => formatDate(v),
    // Only on wide screens: the timeline of the detail carries it.
    classes: 'gt-md',
    headerClasses: 'gt-md',
  },
  { name: 'actions', label: '', field: 'id', align: 'right' },
]);

async function load() {
  loading.value = true;
  error.value = null;
  try {
    const page = await listReturns({
      status: statusFilter.value,
      reason: reasonFilter.value,
      search: search.value,
      skip: (pagination.value.page - 1) * PAGE_SIZE,
      limit: PAGE_SIZE,
    });
    rows.value = page.data;
    count.value = page.count;
    pagination.value = { ...pagination.value, rowsNumber: page.count };
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    loading.value = false;
  }
}

function reload() {
  pagination.value = { ...pagination.value, page: 1 };
  void load();
}

function onRequest(props: Parameters<NonNullable<QTableProps['onRequest']>>[0]) {
  pagination.value = { ...pagination.value, page: props.pagination.page ?? 1 };
  void load();
}

// --- Detail -------------------------------------------------------------------

const dialog = ref(false);
const detail = ref<AdminReturnDetail | null>(null);
const openingId = ref<string | null>(null);
const notice = ref<string | null>(null);
const noticeTone = ref<'success' | 'warning'>('success');
const actionError = ref<string | null>(null);
const staffNote = ref<string | null>(null);
const savingNote = ref(false);
const thumbs = reactive<Record<string, string>>({});

function can(action: ReturnAction): boolean {
  return (detail.value?.actions ?? []).includes(action);
}

const noActionText = computed(() => {
  const status = detail.value?.status;
  if (status === 'requested') return t('returns.waits_decision');
  if (status === 'accepted') return t('returns.waits_parcel');
  if (status === 'received') return t('returns.waits_refund');
  if (status === 'refund_pending') return t('returns.waits_refund_end');
  return t('returns.no_action');
});

const timeline = computed(() => {
  const d = detail.value;
  if (!d) return [];
  const steps = [
    { key: 'requested', label: t('returns.step_requested'), at: d.requested_at, by: null },
    {
      key: 'decided',
      label: d.status === 'rejected' ? t('returns.step_rejected') : t('returns.step_accepted'),
      at: d.decided_at ?? null,
      by: d.decided_by ?? null,
    },
    {
      key: 'received',
      label: t('returns.step_received'),
      at: d.received_at ?? null,
      by: d.received_by ?? null,
    },
    {
      key: 'refund_requested',
      label: t('returns.step_refund_requested'),
      at: d.refund_requested_at ?? null,
      by: d.refund_requested_by ?? null,
    },
    {
      key: 'refunded',
      label: t('returns.step_refunded'),
      at: d.refunded_at ?? null,
      by: d.refunded_by ?? null,
    },
    {
      key: 'closed',
      label: t('returns.step_closed'),
      at: d.closed_at ?? null,
      by: d.closed_by ?? null,
    },
  ];
  // A refused return stops at the decision; a return closed without refund
  // skips the refund steps.
  if (d.status === 'rejected') return steps.slice(0, 2);
  if (d.status === 'closed' && !d.refund_requested_at) {
    return steps.filter((step) => step.key !== 'refund_requested' && step.key !== 'refunded');
  }
  return steps;
});

function formatAmount(amount: string): string {
  return formatMoney(amount, detailCurrency.value);
}

const detailCurrency = computed(
  () => detail.value?.currency ?? detail.value?.order_currency ?? shopConfig.currency,
);

/** The refund was asked: its amounts are frozen on the return. */
const refundAsked = computed(() => !!detail.value?.refund_requested_at);

const downloadingNote = ref(false);

async function downloadNote() {
  const note = detail.value?.credit_note;
  if (!note) return;
  downloadingNote.value = true;
  try {
    await downloadCreditNotePdf(note);
  } catch (err) {
    $q.notify({ type: 'negative', message: extractApiError(err) ?? t('common.load_failed') });
  } finally {
    downloadingNote.value = false;
  }
}

function clearThumbs() {
  for (const [id, url] of Object.entries(thumbs)) {
    URL.revokeObjectURL(url);
    delete thumbs[id];
  }
}

async function loadThumbs(value: AdminReturnDetail) {
  for (const photo of value.photos ?? []) {
    if (!photo.mime.startsWith('image/') || thumbs[photo.id]) continue;
    try {
      const blob = await fetchReturnPhoto(value.id, photo.id);
      thumbs[photo.id] = URL.createObjectURL(blob);
    } catch {
      // The file icon stays; the download still reports its error.
    }
  }
}

function show(value: AdminReturnDetail) {
  detail.value = value;
  staffNote.value = value.staff_note ?? null;
  void loadThumbs(value);
}

async function openDetail(id: string) {
  openingId.value = id;
  notice.value = null;
  noticeTone.value = 'success';
  actionError.value = null;
  try {
    const value = await getReturn(id);
    clearThumbs();
    show(value);
    dialog.value = true;
    if (route.params['id'] !== id)
      void router.replace({ path: `/returns/${id}`, query: route.query });
  } catch (err) {
    $q.notify({ type: 'negative', message: extractApiError(err) ?? t('common.load_failed') });
  } finally {
    openingId.value = null;
  }
}

async function downloadPhoto(photo: AdminReturnPhoto) {
  if (!detail.value) return;
  try {
    const blob = await fetchReturnPhoto(detail.value.id, photo.id);
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = photo.filename;
    link.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    $q.notify({ type: 'negative', message: extractApiError(err) ?? t('common.load_failed') });
  }
}

async function saveNote() {
  if (!detail.value) return;
  savingNote.value = true;
  actionError.value = null;
  try {
    show(await updateReturnNote(detail.value.id, staffNote.value));
    $q.notify({ type: 'positive', message: t('returns.note_saved') });
  } catch (err) {
    actionError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    savingNote.value = false;
  }
}

// --- Actions ------------------------------------------------------------------

type ActionKind = Extract<ReturnAction, 'accept' | 'reject' | 'receive' | 'close'>;
interface ReceiveLineForm {
  order_line_id: string;
  product_name: string;
  requested: number;
  received_quantity: number;
  condition: ReturnCondition | null;
}

const actionDialog = ref(false);
const action = ref<ActionKind | null>(null);
const message = ref('');
const receiveLines = ref<ReceiveLineForm[]>([]);
const submitting = ref(false);
const formError = ref<string | null>(null);

const actionTitle = computed(() => {
  switch (action.value) {
    case 'accept':
      return t('returns.accept_title', { number: detail.value?.number ?? '' });
    case 'reject':
      return t('returns.reject_title', { number: detail.value?.number ?? '' });
    case 'receive':
      return t('returns.receive_title', { number: detail.value?.number ?? '' });
    case 'close':
      return t('returns.close_title', { number: detail.value?.number ?? '' });
    default:
      return '';
  }
});

const actionHint = computed(() => {
  switch (action.value) {
    case 'accept':
      return detail.value?.return_shipping_paid_by === 'customer'
        ? t('returns.accept_hint_customer')
        : t('returns.accept_hint_shop');
    case 'reject':
      return t('returns.reject_hint');
    case 'receive':
      return t('returns.receive_hint');
    case 'close':
      return t('returns.close_hint');
    default:
      return '';
  }
});

function destination(line: ReceiveLineForm): string {
  if (!line.received_quantity) return t('returns.where_nothing');
  if (line.condition === 'resellable') {
    return t('returns.where_sellable', { n: line.received_quantity });
  }
  if (line.condition === 'damaged' || line.condition === 'defective') {
    return t('returns.where_after_sales', { n: line.received_quantity });
  }
  return t('returns.where_choose');
}

const formValid = computed(() => {
  if (action.value === 'reject') return message.value.trim().length >= 3;
  if (action.value === 'receive') {
    return receiveLines.value.every(
      (line) =>
        Number.isInteger(line.received_quantity) &&
        line.received_quantity >= 0 &&
        line.received_quantity <= line.requested &&
        (line.received_quantity === 0 || line.condition !== null),
    );
  }
  return true;
});

function openAction(kind: ActionKind) {
  if (!detail.value) return;
  action.value = kind;
  message.value = '';
  formError.value = null;
  receiveLines.value = (detail.value.lines ?? []).map((line) => ({
    order_line_id: line.order_line_id,
    product_name: line.product_name,
    requested: line.quantity,
    received_quantity: line.quantity,
    condition: null,
  }));
  actionDialog.value = true;
}

const SUCCESS: Record<ActionKind, string> = {
  accept: 'returns.accepted_ok',
  reject: 'returns.rejected_ok',
  receive: 'returns.received_ok',
  close: 'returns.closed_ok',
};

async function submitAction() {
  const current = detail.value;
  const kind = action.value;
  if (!current || !kind || !formValid.value) return;
  submitting.value = true;
  formError.value = null;
  try {
    let updated: AdminReturnDetail;
    if (kind === 'accept') updated = await acceptReturn(current.id, message.value);
    else if (kind === 'reject') updated = await rejectReturn(current.id, message.value);
    else if (kind === 'close') updated = await closeReturn(current.id, message.value);
    else {
      updated = await receiveReturn(
        current.id,
        receiveLines.value.map((line) => ({
          order_line_id: line.order_line_id,
          received_quantity: line.received_quantity,
          condition: line.received_quantity > 0 ? line.condition : null,
        })),
      );
    }
    show(updated);
    actionDialog.value = false;
    noticeTone.value = 'success';
    notice.value = t(SUCCESS[kind]);
    void load();
    void pending.refresh();
  } catch (err) {
    formError.value = extractApiError(err) ?? t('common.action_failed');
  } finally {
    submitting.value = false;
  }
}

// --- Refund (lot 4) ---------------------------------------------------------------

const refundDialog = ref(false);
const proposal = ref<AdminRefundProposal | null>(null);
const proposalLoading = ref(false);
const refundError = ref<string | null>(null);
const refunding = ref(false);
const refundForm = reactive<RefundFormValues>({
  deductions: {},
  deductionReason: '',
  includeFees: false,
  returnShipping: null,
});

const proposalCurrency = computed(() => proposal.value?.currency ?? detailCurrency.value);
const decimals = computed(() => decimalsOf(proposalCurrency.value));

function money(amount: string | number): string {
  return formatMoney(amount, proposalCurrency.value);
}

function moneyMinor(minor: number): string {
  return formatMoney(minor / 10 ** decimals.value, proposalCurrency.value);
}

function ratePct(rate: string): string {
  return `${Number(rate).toLocaleString(intlLocale())} %`;
}

/** Text of an error code of the shared catalogue (never the server's text). */
function codeText(code: string, details?: Record<string, string>): string {
  return apiErrorText(code, details ?? null, currentLocale()) ?? t('common.action_failed');
}

const preview = computed(() => {
  if (!proposal.value) return null;
  return previewRefund(proposal.value, refundForm, {
    decimals: decimals.value,
    hasIban: !!detail.value?.iban_masked,
    format: moneyMinor,
  });
});

function lineInvalid(orderLineId: string): boolean {
  return !!preview.value?.issues.some(
    (issue) =>
      issue.code === 'return.refund.deduction_invalid' && issue.orderLineId === orderLineId,
  );
}

/** What stops the refund besides the blockers already listed. */
const formIssues = computed(() => {
  const blockers = new Set(proposal.value?.blockers ?? []);
  const seen = new Set<string>();
  return (preview.value?.issues ?? []).filter((issue) => {
    if (issue.orderLineId || blockers.has(issue.code) || seen.has(issue.code)) return false;
    seen.add(issue.code);
    return true;
  });
});

const canRefund = computed(
  () =>
    !!proposal.value &&
    !!preview.value &&
    !proposalLoading.value &&
    proposal.value.blockers.every((code) => code === 'return.refund.iban_missing') &&
    preview.value.issues.length === 0,
);

async function openRefund() {
  const current = detail.value;
  if (!current) return;
  proposal.value = null;
  refundError.value = null;
  refundForm.deductions = {};
  refundForm.deductionReason = '';
  refundForm.includeFees = false;
  refundForm.returnShipping = null;
  refundDialog.value = true;
  proposalLoading.value = true;
  try {
    const value = await getRefundProposal(current.id);
    proposal.value = value;
    refundForm.includeFees = value.fees_default && Number(value.fees_available) > 0;
  } catch (err) {
    refundError.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    proposalLoading.value = false;
  }
}

function refundNotice(value: AdminReturnDetail): { text: string; tone: 'success' | 'warning' } {
  if (value.status === 'refunded') return { text: t('returns.refund_ok'), tone: 'success' };
  // Something left to refund: a provider failed (the refunds waiting for a
  // transfer or a confirmation are not outstanding).
  if (Number(value.outstanding_amount ?? 0) > 0) {
    return { text: t('returns.refund_failed_ok'), tone: 'warning' };
  }
  return { text: t('returns.refund_pending_ok'), tone: 'success' };
}

async function submitRefund() {
  const current = detail.value;
  if (!current || !proposal.value || !preview.value || !canRefund.value) return;
  refunding.value = true;
  refundError.value = null;
  try {
    const updated = await refundReturn(
      current.id,
      refundBody(proposal.value, refundForm, preview.value, decimals.value),
    );
    show(updated);
    refundDialog.value = false;
    void awaitCreditNote(updated);
    const result = refundNotice(updated);
    notice.value = result.text;
    noticeTone.value = result.tone;
    void load();
    void pending.refresh();
  } catch (err) {
    refundError.value = extractApiError(err) ?? t('common.action_failed');
  } finally {
    refunding.value = false;
  }
}

type FollowUpKind = 'retry_refund' | 'confirm_refund' | 'confirm_transfer' | 'mark_refund_failed';

const followDialog = ref(false);
const followKind = ref<FollowUpKind | null>(null);
const followError = ref<string | null>(null);
const following = ref(false);
const transferReference = ref('');
const iban = ref<ReturnIban | null>(null);
const revealing = ref(false);
const retryMethod = ref<RetryRefundMethod>('original');
const followRefund = ref<AdminReturnRefund | null>(null);
const retryMethodOptions = computed(() => [
  { value: 'original', label: t('returns.retry_method_original') },
  { value: 'store_credit', label: t('returns.retry_method_store_credit') },
]);

const detailDecimals = computed(() => decimalsOf(detailCurrency.value));

/** The unit price the customer paid (the line's discount spread over its
 *  units): what the proposal and the credit note start from. */
function netUnitPrice(line: AdminReturnLine): number {
  const bought = Number(line.quantity_bought) || 1;
  const gross = Number(line.unit_price);
  const net = (gross * bought - Number(line.discount_amount ?? 0)) / bought;
  const factor = 10 ** detailDecimals.value;
  return Math.round(net * factor) / factor;
}

function detailMinor(minor: number): string {
  return formatMoney(minor / 10 ** detailDecimals.value, detailCurrency.value);
}

const pendingManual = computed(() =>
  pendingAmount(detail.value?.refunds ?? [], 'manual', detailDecimals.value),
);

const followTitle = computed(() => {
  const number = detail.value?.number ?? '';
  if (followKind.value === 'retry_refund') return t('returns.retry_refund_title', { number });
  if (followKind.value === 'confirm_refund') return t('returns.confirm_refund_title', { number });
  if (followKind.value === 'confirm_transfer') {
    return t('returns.confirm_transfer_title', { number });
  }
  if (followKind.value === 'mark_refund_failed') {
    return t('returns.mark_refund_failed_title', { number });
  }
  return '';
});

const followHint = computed(() => {
  const d = detail.value;
  if (!d) return '';
  if (followKind.value === 'retry_refund') {
    return t('returns.retry_refund_hint', {
      amount: detailMinor(toMinor(d.outstanding_amount, detailDecimals.value)),
    });
  }
  if (followKind.value === 'confirm_refund') {
    return t('returns.confirm_refund_hint', {
      amount: detailMinor(pendingAmount(d.refunds ?? [], 'provider', detailDecimals.value)),
    });
  }
  if (followKind.value === 'confirm_transfer') {
    return t('returns.confirm_transfer_hint', { amount: detailMinor(pendingManual.value) });
  }
  if (followKind.value === 'mark_refund_failed' && followRefund.value) {
    return t('returns.mark_refund_failed_hint', {
      amount: detailMinor(toMinor(followRefund.value.amount, detailDecimals.value)),
    });
  }
  return '';
});

function openFollowUp(kind: FollowUpKind, refund: AdminReturnRefund | null = null) {
  followKind.value = kind;
  followRefund.value = refund;
  retryMethod.value = 'original';
  followError.value = null;
  transferReference.value = '';
  iban.value = null;
  followDialog.value = true;
}

async function showIban() {
  const current = detail.value;
  if (!current) return;
  revealing.value = true;
  followError.value = null;
  try {
    iban.value = await revealReturnIban(current.id);
  } catch (err) {
    followError.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    revealing.value = false;
  }
}

const FOLLOW_SUCCESS: Record<FollowUpKind, string> = {
  retry_refund: 'returns.retry_refund_ok',
  confirm_refund: 'returns.confirm_refund_ok',
  confirm_transfer: 'returns.confirm_transfer_ok',
  mark_refund_failed: 'returns.mark_refund_failed_ok',
};

/**
 * The credit note is issued a moment after the refund ends (outbox → worker):
 * ask again a few times so its link appears without reopening the return.
 */
async function awaitCreditNote(value: AdminReturnDetail) {
  if (value.status !== 'refunded' || value.credit_note) return;
  for (let attempt = 0; attempt < 5; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 1500));
    if (!dialog.value || detail.value?.id !== value.id) return;
    const fresh = await getReturn(value.id).catch(() => null);
    if (fresh?.credit_note && detail.value?.id === value.id) {
      detail.value = { ...detail.value, credit_note: fresh.credit_note };
      return;
    }
  }
}

async function submitFollowUp() {
  const current = detail.value;
  const kind = followKind.value;
  if (!current || !kind) return;
  following.value = true;
  followError.value = null;
  try {
    let updated: AdminReturnDetail;
    if (kind === 'retry_refund') {
      updated = await retryReturnRefund(current.id, retryMethod.value);
    } else if (kind === 'confirm_refund') updated = await confirmReturnRefunds(current.id);
    else if (kind === 'mark_refund_failed') {
      if (!followRefund.value) return;
      updated = await markReturnRefundFailed(current.id, followRefund.value.id);
    } else updated = await confirmReturnTransfer(current.id, transferReference.value);
    show(updated);
    followDialog.value = false;
    void awaitCreditNote(updated);
    if (kind === 'retry_refund') {
      const result = refundNotice(updated);
      notice.value = result.text;
      noticeTone.value = result.tone;
    } else {
      notice.value = t(FOLLOW_SUCCESS[kind]);
      noticeTone.value = 'success';
    }
    void load();
    void pending.refresh();
  } catch (err) {
    followError.value = extractApiError(err) ?? t('common.action_failed');
  } finally {
    following.value = false;
  }
}

// The IBAN in clear never outlives the dialog it was asked for.
watch(followDialog, (open) => {
  if (!open) iban.value = null;
});

// --- Address ------------------------------------------------------------------

// Closed: the address no longer names the return (a reload stays on the list).
watch(dialog, (open) => {
  if (open) return;
  clearThumbs();
  if (route.params['id']) void router.replace({ path: '/returns', query: route.query });
});

// The team's e-mail links to `/returns/<id>`: the return opens on arrival.
watch(
  () => route.params['id'],
  (id) => {
    if (typeof id === 'string' && id && !(dialog.value && detail.value?.id === id))
      void openDetail(id);
    // Back to `/returns` (the browser's Back button): the open return closes.
    else if (!id && dialog.value) dialog.value = false;
  },
);

onMounted(() => {
  void access.load();
  void load();
  const id = route.params['id'];
  if (typeof id === 'string' && id) void openDetail(id);
});

onBeforeUnmount(clearThumbs);
</script>

<style scoped lang="scss">
.returns-table :deep(tbody tr) {
  cursor: pointer;
}

.return-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.return-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.return-grid {
  display: grid;
  grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
  gap: 24px;

  @media (max-width: 1023px) {
    grid-template-columns: minmax(0, 1fr);
  }
}

.return-timeline {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;

  li {
    display: flex;
    flex-direction: column;
    padding-left: 14px;
    border-left: 2px solid var(--n-line);
    color: var(--n-ink-3);

    &.is-done {
      border-left-color: var(--n-accent);
      color: var(--n-ink);
    }
  }
}

.pre-line {
  white-space: pre-line;
}

.return-photos {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

.return-photo {
  width: 120px;
  padding: 6px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--n-line);
  border-radius: var(--n-radius);
  background: var(--n-surface);
  color: var(--n-ink-2);
  cursor: pointer;

  img {
    width: 100%;
    height: 90px;
    object-fit: cover;
    border-radius: 4px;
  }

  &:hover {
    border-color: var(--n-line-2);
  }
}

.return-photo__name {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
}

.receive-line {
  display: grid;
  grid-template-columns: minmax(0, 2fr) 110px minmax(0, 1fr);
  gap: 8px 12px;
  align-items: center;
  padding: 10px 0;
  border-bottom: 1px solid var(--n-line);

  @media (max-width: 599px) {
    grid-template-columns: minmax(0, 1fr);
  }
}

.receive-line__product {
  display: flex;
  flex-direction: column;
}

.refund-deduction {
  width: 130px;
}

.refund-shipping {
  max-width: 320px;
}

.refund-allocation {
  margin: 4px 0 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 4px;

  li {
    display: flex;
    justify-content: space-between;
    gap: 12px;
  }
}

.receive-line__where {
  grid-column: 1 / -1;
  color: var(--n-ink-2);
}
</style>
