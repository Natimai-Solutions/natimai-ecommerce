<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('quotes.title')" :hint="$t('quotes.hint')">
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
        :aria-label="$t('quotes.search')"
        v-model="search"
        dense
        outlined
        clearable
        debounce="300"
        :placeholder="$t('quotes.search')"
        style="min-width: 240px"
        @update:model-value="load"
      >
        <template #prepend><q-icon name="ph:magnifying-glass" /></template>
      </q-input>
      <q-select
        v-model="contextFilter"
        :options="contextOptions"
        :label="$t('quotes.source')"
        emit-value
        map-options
        dense
        outlined
        clearable
        style="min-width: 180px"
        data-testid="quote-source-filter"
        @update:model-value="load"
      />
      <q-toggle v-model="openOnly" :label="$t('quotes.todo_only')" @update:model-value="load" />
      <q-space />
      <ColumnChooser
        :options="columnView.options.value"
        :hidden="columnView.hidden.value"
        @toggle="columnView.setHidden"
        @reset="columnView.reset"
      />
    </div>

    <AppNotice v-if="error" tone="error" class="q-mb-md">{{ error }}</AppNotice>

    <div v-if="loading" class="text-center q-pa-lg">
      <q-spinner size="2em" />
    </div>

    <div v-else-if="rows.length === 0" class="app-empty">
      <q-icon name="ph:chat-text" size="28px" class="text-subtle" />
      <h3>{{ $t('quotes.none') }}</h3>
      <p>
        {{
          search || openOnly || contextFilter ? $t('quotes.none_filtered') : $t('quotes.none_yet')
        }}
      </p>
    </div>

    <q-table
      v-else
      :rows="rows"
      :columns="columns"
      :visible-columns="columnView.visibleColumns.value"
      row-key="quote_request_id"
      flat
      bordered
      :rows-per-page-options="[0]"
      hide-pagination
      @row-click="onRowClick"
    >
      <template #body-cell-client="props">
        <q-td :props="props">
          <div>{{ props.row.full_name || props.row.email }}</div>
          <div class="text-caption text-subtle">
            {{ props.row.full_name ? props.row.email : '' }}
            <span v-if="props.row.phone"> — {{ props.row.phone }}</span>
          </div>
        </q-td>
      </template>
      <template #body-cell-number="props">
        <q-td :props="props" class="font-mono">{{ props.value }}</q-td>
      </template>
      <template #body-cell-origin="props">
        <q-td :props="props">
          <StatusTag
            :icon="props.row.is_registered_customer ? 'ph:user-check' : 'ph:user'"
            :label="props.row.is_registered_customer ? $t('quotes.customer') : $t('quotes.visitor')"
          />
        </q-td>
      </template>
      <template #body-cell-source="props">
        <q-td :props="props">
          {{ sourceLabel(props.row) }}
          <q-btn
            v-if="props.row.context_url"
            flat
            round
            dense
            size="sm"
            icon="ph:arrow-square-out"
            :href="props.row.context_url"
            target="_blank"
            rel="noopener"
            :aria-label="$t('quotes.open_page')"
            @click.stop
          >
            <q-tooltip>{{ $t('quotes.open_page') }}</q-tooltip>
          </q-btn>
        </q-td>
      </template>
      <template #body-cell-total="props">
        <q-td :props="props" class="font-mono">{{ props.value }}</q-td>
      </template>
      <template #body-cell-status="props">
        <q-td :props="props">
          <StatusTag
            :label="quoteStatusLabel(props.row.status)"
            :tone="quoteStatusTone(props.row.status)"
            :icon="toneIcon(quoteStatusTone(props.row.status))"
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
            :label="$t('quotes.detail')"
            :loading="openingId === props.row.quote_request_id"
            @click="openDetail(props.row.quote_request_id)"
          />
        </q-td>
      </template>
    </q-table>

    <!-- Détail + suivi -->
    <q-dialog v-model="dialog">
      <q-card class="app-dialog app-dialog--wide">
        <q-card-section class="app-dialog__head">
          <div class="quote-head">
            <h2 class="app-dialog__title">
              {{ $t('quotes.request_of', { name: detail?.full_name || detail?.email }) }}
            </h2>
            <StatusTag
              v-if="detail"
              :label="quoteStatusLabel(detail.status)"
              :tone="quoteStatusTone(detail.status)"
              :icon="toneIcon(quoteStatusTone(detail.status))"
            />
          </div>
          <p v-if="detail" class="app-dialog__text">
            {{ $t('quotes.received_on', { date: formatDateTime(detail.created_at) }) }}
            {{ detail.is_registered_customer ? $t('quotes.registered') : $t('quotes.anonymous') }}
            <span v-if="detail.phone"> — {{ detail.phone }}</span>
            <br />
            {{ $t('quotes.sent_from', { source: sourceLabel(detail) }) }}
            <a
              v-if="detail.context_url"
              :href="detail.context_url"
              target="_blank"
              rel="noopener"
              data-testid="quote-origin-link"
            >
              {{ $t('quotes.open_page') }}
            </a>
          </p>
        </q-card-section>

        <q-card-section v-if="detail">
          <AppNotice v-if="detail.status === 'email_failed'" tone="error" dense class="q-mb-md">
            {{ $t('quotes.mail_failed') }}
          </AppNotice>

          <dl v-if="detail.shipping_address || detail.notes" class="admin-dl q-mb-md">
            <template v-if="detail.shipping_address">
              <dt>{{ $t('quotes.address') }}</dt>
              <dd>{{ detail.shipping_address }}</dd>
            </template>
            <template v-if="detail.notes">
              <dt>{{ $t('quotes.customer_message') }}</dt>
              <dd style="white-space: pre-line">{{ detail.notes }}</dd>
            </template>
          </dl>

          <h3 v-if="detail.items.length || detail.context_type === 'cart'" class="admin-subtitle">
            {{ detail.context_type === 'cart' ? $t('quotes.cart') : $t('quotes.page_items') }}
            <span class="text-muted text-weight-regular">{{
              $t('quotes.n_items', { n: detail.item_count })
            }}</span>
          </h3>
          <q-markup-table v-if="detail.items.length" flat bordered dense class="q-mb-sm">
            <thead>
              <tr>
                <th class="text-left">{{ $t('quotes.product') }}</th>
                <th class="text-right">{{ $t('quotes.qty') }}</th>
                <th class="text-right">{{ $t('quotes.unit') }}</th>
                <th class="text-right">{{ $t('quotes.total') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(item, index) in detail.items" :key="index">
                <td class="text-left">{{ item.product_name ?? '—' }}</td>
                <td class="text-right font-mono">{{ item.quantity ?? '—' }}</td>
                <td class="text-right font-mono">{{ item.unit_price ?? '—' }}</td>
                <td class="text-right font-mono">{{ item.line_total ?? '—' }}</td>
              </tr>
            </tbody>
          </q-markup-table>
          <div v-if="detail.subtotal_amount" class="app-kv q-mb-md">
            <span>{{ $t('quotes.subtotal') }}</span>
            <span class="font-mono">{{ detail.subtotal_amount }} {{ detail.currency }}</span>
          </div>

          <q-separator class="q-my-lg" />

          <!-- Le devis : lignes au prix consenti, livraison, validité, PDF -->
          <div class="quote-head q-mb-sm">
            <h3 class="admin-subtitle q-mb-none">
              {{ $t('quotes.quote') }}
              <span v-if="detail.quote_number" class="font-mono">{{ detail.quote_number }}</span>
              <span v-if="detail.quoted_at" class="text-caption text-muted text-weight-regular">
                {{ $t('quotes.issued_on', { date: formatDateTime(detail.quoted_at) }) }}
              </span>
            </h3>
            <q-btn
              v-if="detail.quote_number"
              flat
              dense
              no-caps
              icon="ph:file-pdf"
              label="PDF"
              @click="downloadQuotePdf(detail.quote_request_id, detail.quote_number)"
            />
          </div>
          <AppNotice v-if="detail.order_id" tone="success" dense class="q-mb-sm">
            {{ $t('quotes.ordered') }}
            <router-link :to="`/orders/${detail.order_id}`" class="admin-link">{{
              $t('quotes.see_order')
            }}</router-link>.
          </AppNotice>
          <!-- Customer service (lot ROLE): reads the request, sales answers it. -->
          <q-markup-table
            v-else-if="!canEdit"
            flat
            bordered
            dense
            class="q-mb-sm"
            data-testid="quote-lines-readonly"
          >
            <thead>
              <tr>
                <th class="text-left">{{ $t('quotes.designation') }}</th>
                <th class="text-right">{{ $t('quotes.qty') }}</th>
                <th class="text-right">{{ $t('quotes.unit_ttc') }}</th>
                <th class="text-right">{{ $t('quotes.total') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(line, index) in issueLines" :key="index">
                <td>
                  {{ line.product_name }}
                  <div
                    v-if="line.logistics_warnings?.length"
                    class="text-caption text-warning"
                    data-testid="quote-line-logistics"
                  >
                    {{ $t('quotes.logistics_missing') }}
                  </div>
                </td>
                <td class="text-right font-mono">{{ line.quantity }}</td>
                <td class="text-right font-mono">{{ line.unit_price }}</td>
                <td class="text-right font-mono">{{ lineTotal(line) }}</td>
              </tr>
            </tbody>
          </q-markup-table>
          <template v-else>
            <q-markup-table flat bordered dense class="q-mb-sm">
              <thead>
                <tr>
                  <th class="text-left">{{ $t('quotes.designation') }}</th>
                  <th class="text-right">{{ $t('quotes.qty') }}</th>
                  <th class="text-right">{{ $t('quotes.unit_ttc') }}</th>
                  <th class="text-right">{{ $t('quotes.total') }}</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(line, index) in issueLines" :key="index">
                  <td>
                    <q-input
                      v-model="line.product_name"
                      dense
                      outlined
                      :aria-label="`${$t('quotes.designation')} — ${index + 1}`"
                    />
                    <div v-if="!line.product_id" class="text-caption text-warning">
                      {{ $t('quotes.off_catalogue') }}
                    </div>
                    <!-- A parent whose variant was not chosen, an archived or
                         unpublishable article: the quote cannot be issued
                         with it (the customer could never order it). -->
                    <div
                      v-else-if="line.order_blocker"
                      class="text-caption text-negative"
                      data-testid="quote-line-blocked"
                    >
                      {{
                        line.order_blocker === 'cart.product.has_variants'
                          ? $t('quotes.choose_variant')
                          : $t('quotes.not_orderable')
                      }}
                    </div>
                    <!-- Sold on quote, published without weight or customs
                         rate: the delivery and the customs are to check. -->
                    <div
                      v-if="line.logistics_warnings?.length"
                      class="text-caption text-warning"
                      data-testid="quote-line-logistics"
                    >
                      {{ $t('quotes.logistics_missing') }}
                    </div>
                  </td>
                  <td>
                    <q-input
                      :aria-label="`${$t('quotes.qty')} — ${index + 1}`"
                      v-model.number="line.quantity"
                      type="number"
                      min="1"
                      dense
                      outlined
                      style="width: 70px"
                    />
                  </td>
                  <td>
                    <q-input
                      :aria-label="`${$t('quotes.unit_ttc')} — ${index + 1}`"
                      v-model="line.unit_price"
                      type="number"
                      min="0"
                      dense
                      outlined
                      style="width: 120px"
                    />
                  </td>
                  <td class="text-right font-mono">{{ lineTotal(line) }}</td>
                  <td>
                    <q-btn
                      :aria-label="$t('quotes.remove_line')"
                      flat
                      round
                      dense
                      icon="ph:x"
                      @click="issueLines.splice(index, 1)"
                    >
                      <q-tooltip>{{ $t('quotes.remove_line') }}</q-tooltip>
                    </q-btn>
                  </td>
                </tr>
              </tbody>
            </q-markup-table>
            <q-select
              :model-value="null"
              :options="catalogueChoices"
              :label="$t('quotes.catalogue_line')"
              :hint="$t('quotes.catalogue_line_hint')"
              use-input
              input-debounce="300"
              outlined
              dense
              hide-selected
              class="q-mb-sm"
              style="max-width: 420px"
              data-testid="quote-catalogue-line"
              @filter="filterCatalogue"
              @update:model-value="addCatalogueLine"
            >
              <template #no-option>
                <q-item>
                  <q-item-section class="text-subtle">{{
                    $t('quotes.catalogue_none')
                  }}</q-item-section>
                </q-item>
              </template>
            </q-select>
            <q-btn
              flat
              dense
              no-caps
              icon="ph:plus"
              :label="$t('quotes.free_line')"
              class="q-mb-sm"
              @click="
                issueLines.push({
                  product_id: null,
                  product_name: '',
                  quantity: 1,
                  unit_price: '0',
                })
              "
            />
            <!-- What the delivery price pays for: the customer orders the
                 quote with this mode, in this zone, and no other. -->
            <div class="row q-col-gutter-sm q-mb-sm">
              <q-select
                v-model="deliveryPlaceId"
                class="col-6"
                :options="shownZones"
                :label="$t('quotes.delivery_zone')"
                :placeholder="deliveryPlaceId ? undefined : $t('quotes.delivery_any_zone')"
                stack-label
                use-input
                hide-selected
                fill-input
                input-debounce="0"
                emit-value
                map-options
                clearable
                dense
                outlined
                data-testid="quote-delivery-zone"
                @filter="filterZones"
                @update:model-value="onDeliveryZone"
              />
              <q-select
                :model-value="deliveryKey"
                class="col-6"
                :options="deliveryChoices"
                :label="$t('quotes.delivery_mode')"
                :hint="deliveryError ? undefined : $t('quotes.delivery_hint')"
                :error="!!deliveryError"
                :error-message="deliveryError ?? ''"
                :loading="deliveryLoading"
                emit-value
                map-options
                dense
                outlined
                data-testid="quote-delivery-mode"
                @popup-show="loadDeliveryOptions"
                @update:model-value="chooseDelivery"
              />
            </div>
            <div class="row q-col-gutter-sm">
              <q-input
                v-model="issueForm.shipping_fee_amount"
                class="col-4"
                type="number"
                min="0"
                :label="$t('quotes.shipping')"
                dense
                outlined
              />
              <q-input
                v-model="issueForm.valid_until"
                class="col-4"
                type="date"
                :label="$t('quotes.valid_until')"
                dense
                outlined
                clearable
                :hint="$t('quotes.valid_hint', { days: detail.default_validity_days ?? 15 })"
              />
              <div class="col-4 text-right text-weight-medium q-pt-sm">
                {{ $t('quotes.total_label') }}
                <span class="font-mono">{{ issueTotal }} {{ detail.currency ?? '' }}</span>
              </div>
            </div>
            <q-input
              v-model="issueForm.customer_message"
              type="textarea"
              autogrow
              dense
              outlined
              :label="$t('quotes.message')"
              class="q-mt-sm"
            />
            <div class="row items-center q-mt-sm q-gutter-sm">
              <q-toggle v-model="issueForm.send_email" :label="$t('quotes.send_pdf')" dense />
              <q-space />
              <q-btn
                color="primary"
                unelevated
                no-caps
                icon="ph:paper-plane-tilt"
                :label="detail.quote_number ? $t('quotes.reissue') : $t('quotes.issue')"
                :loading="issuing"
                :disable="issueLines.length === 0 || deliveryKey === null"
                @click="issue"
              />
            </div>
          </template>

          <template v-if="canEdit">
            <q-separator class="q-my-lg" />

            <h3 class="admin-subtitle">{{ $t('quotes.follow_up') }}</h3>
            <q-select
              v-model="editStatus"
              :options="QUOTE_STATUS_OPTIONS"
              emit-value
              map-options
              outlined
              dense
              :label="$t('common.status')"
              class="q-mb-sm"
            />
            <q-input
              v-model="editComment"
              type="textarea"
              outlined
              dense
              autogrow
              :label="$t('quotes.internal')"
            />
          </template>
          <AppNotice v-if="issueNotice" tone="success" dense class="q-mt-sm">
            {{ issueNotice }}
          </AppNotice>
          <AppNotice v-if="saveError" tone="error" dense class="q-mt-sm">
            {{ saveError }}
          </AppNotice>
        </q-card-section>

        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn flat no-caps :label="$t('common.close')" @click="dialog = false" />
          <q-btn
            v-if="canEdit"
            color="primary"
            unelevated
            no-caps
            :label="$t('common.save')"
            :loading="saving"
            @click="save"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>
  </q-page>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { formatDateTime } from '@app/utils';
import { computed, onMounted, ref } from 'vue';
import { useRoute } from 'vue-router';
import type { QTableColumn } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import { toneIcon } from '@app/ui/statusTone';
import PageHeader from '@/components/PageHeader.vue';
import ColumnChooser from '@/components/table/ColumnChooser.vue';
import { useColumnChooser, useRowOpen } from '@/composables/useTableView';
import {
  downloadQuotePdf,
  getQuoteRequest,
  searchQuoteCatalogue,
  issueQuote,
  listQuoteRequests,
  QUOTE_STATUS_OPTIONS,
  quoteStatusTone,
  quoteStatusLabel,
  updateQuoteRequest,
  type AdminQuoteRequestDetail,
  type AdminQuoteRequestListItem,
  quoteDeliveryOptions,
  type QuoteCatalogueItem,
  type QuoteDeliveryOption,
  QUOTE_CONTEXTS,
  type QuoteContext,
  type QuoteLine,
  type QuoteRequestStatus,
} from '@/api/quoteRequests';
import { getGeoTree, type PlaceTreeNode } from '@/api/logistics';
import { extractApiError } from '@/api/errors';
import { deliveryTypeLabel } from '@/utils/deliveryModes';
import { useAccessStore } from '@/stores/access';

const { t } = useI18n();
const route = useRoute();
const access = useAccessStore();
/** Lot ROLE: sales issues and follows up; customer service only reads. */
const canEdit = computed(
  () =>
    !!access.me && (access.me.is_superuser === true || access.me.staff_role !== 'customer_service'),
);

// --- Issuing the quote (lines at the granted price, delivery, validity) ---
const issueLines = ref<QuoteLine[]>([]);
const issueForm = ref({
  shipping_fee_amount: '0',
  valid_until: '',
  customer_message: '',
  send_email: true,
});
// The delivery the fee pays for. No mode is chosen in the operator's place
// (`null`): a quote with no word on its delivery was ordered to any island.
const ARRANGED = 'arranged';
const zones = ref<{ label: string; value: string }[]>([]);
const shownZones = ref<{ label: string; value: string }[]>([]);
const deliveryPlaceId = ref<string | null>(null);
const deliveryKey = ref<string | null>(null);
const deliveryOptions = ref<QuoteDeliveryOption[]>([]);
const declarationFee = ref(0);
const deliveryLoading = ref(false);
const deliveryError = ref<string | null>(null);

function optionKey(type: string, pickupPlaceId?: string | null): string {
  return pickupPlaceId ? `${type}@${pickupPlaceId}` : type;
}
function optionLabel(o: QuoteDeliveryOption): string {
  const name = o.label || deliveryTypeLabel(o.delivery_type, t);
  return o.pickup_place ? `${name} · ${o.pickup_place.name}` : name;
}
const deliveryChoices = computed(() => [
  ...deliveryOptions.value.map((o) => ({
    label: `${optionLabel(o)} — ${Number(o.amount) + declarationFee.value} ${detail.value?.currency ?? ''}`,
    value: optionKey(o.delivery_type, o.pickup_place?.place_id),
  })),
  { label: t('quotes.delivery_arranged'), value: ARRANGED },
]);

async function loadZones() {
  if (zones.value.length) return;
  const found: { label: string; value: string }[] = [];
  const walk = (nodes: PlaceTreeNode[], parent: string | null) => {
    for (const node of nodes) {
      found.push({ label: parent ? `${node.name} (${parent})` : node.name, value: node.id });
      walk(node.children, node.name);
    }
  };
  try {
    walk(await getGeoTree(), null);
    zones.value = found.sort((a, b) => a.label.localeCompare(b.label));
    shownZones.value = zones.value;
  } catch (err) {
    deliveryError.value = extractApiError(err) ?? t('quotes.delivery_failed');
  }
}
function filterZones(term: string, update: (fn: () => void) => void) {
  update(() => {
    const needle = term.trim().toLowerCase();
    shownZones.value = zones.value.filter((z) => z.label.toLowerCase().includes(needle));
  });
}

let latestDelivery = 0;
/** The modes serving the zone, priced for the lines as they stand. */
async function loadDeliveryOptions() {
  if (!detail.value || issueLines.value.length === 0) return;
  const call = ++latestDelivery;
  deliveryLoading.value = true;
  deliveryError.value = null;
  try {
    const res = await quoteDeliveryOptions(detail.value.quote_request_id, {
      lines: linesPayload(),
      place_id: deliveryPlaceId.value,
    });
    if (call !== latestDelivery) return;
    deliveryOptions.value = res.options;
    declarationFee.value = Number(res.customs_declaration_fee) || 0;
    if (!deliveryChoices.value.some((c) => c.value === deliveryKey.value)) {
      deliveryKey.value = null; // the mode does not serve this zone
    }
  } catch (err) {
    if (call === latestDelivery) {
      deliveryError.value = extractApiError(err) ?? t('quotes.delivery_failed');
    }
  } finally {
    if (call === latestDelivery) deliveryLoading.value = false;
  }
}
async function onDeliveryZone() {
  // The price was the other zone's: chosen again.
  deliveryKey.value = null;
  await loadDeliveryOptions();
}
function selectedOption(): QuoteDeliveryOption | undefined {
  return deliveryOptions.value.find(
    (o) => optionKey(o.delivery_type, o.pickup_place?.place_id) === deliveryKey.value,
  );
}
/** Choosing a mode proposes its price, customs declaration included. */
function chooseDelivery(key: string) {
  deliveryKey.value = key;
  const option = selectedOption();
  if (option) {
    issueForm.value.shipping_fee_amount = String(Number(option.amount) + declarationFee.value);
  }
}

const issuing = ref(false);
const issueNotice = ref<string | null>(null);

function lineTotal(line: QuoteLine): string {
  const total = (Number(line.quantity) || 0) * (Number(line.unit_price) || 0);
  return Number.isFinite(total) ? String(Math.round(total * 100) / 100) : '—';
}
const issueTotal = computed(() => {
  const lines = issueLines.value.reduce((sum, l) => sum + (Number(lineTotal(l)) || 0), 0);
  return String(
    Math.round((lines + (Number(issueForm.value.shipping_fee_amount) || 0)) * 100) / 100,
  );
});

function prefillIssue(loaded: AdminQuoteRequestDetail) {
  issueLines.value = loaded.proposed_lines.map((l) => ({
    ...l,
    unit_price: String(Number(l.unit_price)),
  }));
  const snapshot = loaded.quote_snapshot;
  issueForm.value = {
    shipping_fee_amount: snapshot ? String(Number(snapshot.shipping_fee_amount)) : '0',
    valid_until: loaded.valid_until ?? '',
    customer_message: snapshot?.customer_message ?? '',
    send_email: true,
  };
  const delivery = snapshot?.delivery;
  deliveryPlaceId.value = delivery ? delivery.place_id : (loaded.destination_place_id ?? null);
  deliveryKey.value = !delivery
    ? null
    : delivery.delivery_type
      ? optionKey(delivery.delivery_type, delivery.pickup_place_id)
      : ARRANGED;
  // Shown until the modes are read again (opening the list).
  deliveryOptions.value = delivery?.delivery_type
    ? [
        {
          delivery_type: delivery.delivery_type,
          label: delivery.label,
          amount: snapshot?.shipping_fee_amount ?? '0',
          pickup_place: delivery.pickup_place_id
            ? { place_id: delivery.pickup_place_id, name: delivery.pickup_place_name ?? '—' }
            : null,
        },
      ]
    : [];
  declarationFee.value = 0;
  deliveryError.value = null;
  void loadZones();
}

function linesPayload(): QuoteLine[] {
  return issueLines.value.map((l) => ({
    product_id: l.product_id,
    product_name: l.product_name.trim() || t('quotes.item'),
    quantity: Math.max(1, Math.floor(Number(l.quantity) || 1)),
    unit_price: String(Number(l.unit_price) || 0),
    import_service_level: l.import_service_level ?? null,
  }));
}

async function issue() {
  if (!detail.value || deliveryKey.value === null) return;
  const option = selectedOption();
  issuing.value = true;
  saveError.value = null;
  try {
    const result = await issueQuote(detail.value.quote_request_id, {
      lines: linesPayload(),
      delivery: {
        delivery_type: option?.delivery_type ?? null,
        pickup_place_id: option?.pickup_place?.place_id ?? null,
        place_id: deliveryPlaceId.value,
      },
      shipping_fee_amount: String(Number(issueForm.value.shipping_fee_amount) || 0),
      valid_until: issueForm.value.valid_until || null,
      customer_message: issueForm.value.customer_message.trim() || null,
      send_email: issueForm.value.send_email,
    });
    detail.value = result;
    editStatus.value = result.status;
    prefillIssue(result);
    issueNotice.value = result.email_sent
      ? t('quotes.issued_sent', { number: result.quote_number })
      : t('quotes.issued_no_mail', { number: result.quote_number });
    await load();
  } catch (err) {
    saveError.value = extractApiError(err) ?? t('quotes.issue_failed');
  } finally {
    issuing.value = false;
  }
}

// --- A catalogue article added to the quote (lot B): a request made from a
// brand page has no line, and a free line keeps the quote from being ordered.
// Only articles the accepted quote can put in the cart (no parent with
// variants, nothing archived or unpublishable), priced for the requester.
type CatalogueChoice = { value: string; label: string; product: QuoteCatalogueItem };
const catalogueChoices = ref<CatalogueChoice[]>([]);
function filterCatalogue(term: string, update: (fn: () => void) => void) {
  const query = term.trim();
  const quoteId = detail.value?.quote_request_id;
  if (query.length < 2 || !quoteId) {
    update(() => (catalogueChoices.value = []));
    return;
  }
  void searchQuoteCatalogue(quoteId, query)
    .then((found) =>
      update(() => {
        catalogueChoices.value = found.map((p) => ({
          value: p.product_id,
          label: p.reference ? `${p.name} · ${p.reference}` : p.name,
          product: p,
        }));
      }),
    )
    .catch(() => update(() => (catalogueChoices.value = [])));
}
function addCatalogueLine(choice: CatalogueChoice | null) {
  if (!choice) return;
  const existing = issueLines.value.find((l) => l.product_id === choice.product.product_id);
  if (existing) {
    existing.quantity = (Number(existing.quantity) || 0) + 1;
    return;
  }
  issueLines.value.push({
    product_id: choice.product.product_id,
    product_name: choice.product.name,
    quantity: 1,
    // The requester's price today as a starting point; the admin grants the price.
    unit_price: String(Number(choice.product.unit_price) || 0),
  });
}

// --- Where a request comes from (lot B) ---
/** `?source=article` (the « Conseils » list's link) opens the screen filtered. */
const contextFilter = ref<QuoteContext | null>(
  QUOTE_CONTEXTS.find((value) => value === route.query.source) ?? null,
);
const contextOptions = computed(() =>
  QUOTE_CONTEXTS.map((value) => ({
    value,
    label: t(`quotes.source_${value}`),
  })),
);
function sourceLabel(row: AdminQuoteRequestListItem): string {
  const kind = t(`quotes.source_${row.context_type ?? 'cart'}`);
  return row.context_name ? `${kind} — ${row.context_name}` : kind;
}

const rows = ref<AdminQuoteRequestListItem[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);
const search = ref<string | null>(null);
// Vue de travail par défaut : une demande close n'a plus à encombrer la file.
const openOnly = ref(true);

const dialog = ref(false);
const detail = ref<AdminQuoteRequestDetail | null>(null);
const openingId = ref<string | null>(null);
const editStatus = ref<QuoteRequestStatus>('requested');
const editComment = ref('');
const saving = ref(false);
const saveError = ref<string | null>(null);

const columns = computed<QTableColumn[]>(() => [
  {
    name: 'created_at',
    label: t('quotes.col_received'),
    field: 'created_at',
    align: 'left',
    format: (v: string | null) => formatDateTime(v),
  },
  {
    name: 'client',
    label: t('quotes.col_customer'),
    field: 'email',
    align: 'left',
    required: true,
  },
  {
    name: 'number',
    label: t('quotes.col_quote'),
    field: (r: AdminQuoteRequestListItem) => r.quote_number ?? '—',
    align: 'left',
  },
  { name: 'origin', label: t('quotes.col_origin'), field: 'is_registered_customer', align: 'left' },
  { name: 'source', label: t('quotes.source'), field: 'context_type', align: 'left' },
  { name: 'items', label: t('quotes.col_items'), field: 'item_count', align: 'right' },
  {
    name: 'total',
    label: t('quotes.col_subtotal'),
    field: 'subtotal_amount',
    align: 'right',
    format: (v: string | null, row: AdminQuoteRequestListItem) =>
      v ? `${v} ${row.currency ?? ''}`.trim() : '—',
  },
  { name: 'status', label: t('quotes.col_status'), field: 'status', align: 'left' },
  { name: 'actions', label: '', field: 'quote_request_id', align: 'right', required: true },
]);
const columnView = useColumnChooser('quote-requests', columns);
/** The whole row opens the request (the « Detail » button is the keyboard path). */
const onRowClick = useRowOpen<AdminQuoteRequestListItem>(
  (row) => void openDetail(row.quote_request_id),
);

async function load() {
  loading.value = true;
  error.value = null;
  try {
    rows.value = await listQuoteRequests({
      search: search.value ?? undefined,
      openOnly: openOnly.value,
      contextType: contextFilter.value,
    });
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    loading.value = false;
  }
}

async function openDetail(id: string) {
  openingId.value = id;
  saveError.value = null;
  try {
    const loaded = await getQuoteRequest(id);
    detail.value = loaded;
    editStatus.value = loaded.status;
    editComment.value = loaded.admin_comment ?? '';
    prefillIssue(loaded);
    issueNotice.value = null;
    dialog.value = true;
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    openingId.value = null;
  }
}

async function save() {
  if (!detail.value) return;
  saving.value = true;
  saveError.value = null;
  try {
    await updateQuoteRequest(detail.value.quote_request_id, {
      status: editStatus.value,
      admin_comment: editComment.value,
    });
    dialog.value = false;
    // La demande peut sortir du filtre « à traiter » : on recharge la liste
    // plutôt que de patcher la ligne en place.
    await load();
  } catch (err) {
    saveError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>

<style scoped lang="scss">
.quote-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
}
</style>
