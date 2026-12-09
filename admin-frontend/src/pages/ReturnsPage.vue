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
            <AppNotice v-if="notice" tone="success" dense class="q-mb-md">{{ notice }}</AppNotice>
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
                  <td class="text-right font-mono">{{ formatAmount(line.unit_price) }}</td>
                  <td class="text-right font-mono">{{ line.received_quantity ?? '—' }}</td>
                  <td>{{ line.condition ? returnConditionLabel(line.condition) : '—' }}</td>
                </tr>
              </tbody>
            </q-markup-table>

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
  </q-page>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useQuasar, type QTableColumn, type QTableProps } from 'quasar';
import { useRoute, useRouter } from 'vue-router';
import { formatMoney, intlLocale } from '@app/utils';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import { toneIcon } from '@app/ui/statusTone';

import PageHeader from '@/components/PageHeader.vue';
import { extractApiError } from '@/api/errors';
import { orderStatusLabel } from '@/api/orders';
import {
  RETURN_CONDITIONS,
  RETURN_REASONS,
  RETURN_STATUSES,
  acceptReturn,
  closeReturn,
  fetchReturnPhoto,
  getReturn,
  listReturns,
  receiveReturn,
  rejectReturn,
  returnConditionLabel,
  returnReasonLabel,
  returnStatusLabel,
  returnStatusTone,
  updateReturnNote,
  type AdminReturnDetail,
  type AdminReturnListItem,
  type AdminReturnPhoto,
  type ReturnAction,
  type ReturnCondition,
  type ReturnReason,
  type ReturnStatus,
} from '@/api/returns';
import { useAccessStore } from '@/stores/access';
import { useReturnsPendingStore } from '@/stores/returnsPending';
import { useShopConfigStore } from '@/stores/shopConfig';

const { t } = useI18n();
const $q = useQuasar();
const route = useRoute();
const router = useRouter();
const access = useAccessStore();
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
      key: 'closed',
      label: t('returns.step_closed'),
      at: d.closed_at ?? null,
      by: d.closed_by ?? null,
    },
  ];
  // A refused return stops at the decision.
  return d.status === 'rejected' ? steps.slice(0, 2) : steps;
});

function formatAmount(amount: string): string {
  return formatMoney(amount, detail.value?.order_currency ?? shopConfig.currency);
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

type ActionKind = ReturnAction;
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
    notice.value = t(SUCCESS[kind]);
    void load();
    void pending.refresh();
  } catch (err) {
    formError.value = extractApiError(err) ?? t('common.action_failed');
  } finally {
    submitting.value = false;
  }
}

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

.receive-line__where {
  grid-column: 1 / -1;
  color: var(--n-ink-2);
}
</style>
