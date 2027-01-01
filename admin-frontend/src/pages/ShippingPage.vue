<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('shipping.title')" :hint="$t('shipping.hint')">
      <template #actions>
        <q-toggle v-model="showCompleted" :label="$t('shipping.show_done')" dense />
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

    <HelpPanel :title="$t('help.shipping_title')" :items="helpItems" steps storage-key="shipping">
      {{ $t('help.shipping_note') }}
    </HelpPanel>

    <div v-if="error || notice" class="admin-notices">
      <AppNotice v-if="error" tone="error" dense>{{ error }}</AppNotice>
      <AppNotice v-if="notice" tone="success" dense>{{ notice }}</AppNotice>
    </div>

    <!-- Colis à grouper / traiter -->
    <section class="app-section" aria-labelledby="pending-title">
      <div class="app-section__head">
        <h2 id="pending-title" class="app-section__title">{{ $t('shipping.to_group') }}</h2>
        <p class="app-section__hint">
          {{ $t('shipping.to_group_hint') }}
        </p>
      </div>

      <div v-if="selected.length" class="admin-toolbar">
        <q-btn
          color="primary"
          unelevated
          no-caps
          icon="ph:package"
          :label="$t('shipping.create_n', { n: selected.length })"
          @click="openCreate"
        />
      </div>

      <q-table
        v-model:selected="selected"
        :rows="visiblePending"
        :columns="pendingColumns"
        row-key="tracking_id"
        selection="multiple"
        flat
        bordered
        :rows-per-page-options="[0]"
        hide-pagination
        :loading="loading"
      >
        <template #body-cell-order="props">
          <q-td :props="props">
            <router-link
              :to="`/orders/${props.row.order_id}`"
              class="admin-link font-mono"
              :title="props.row.order_id"
              >#{{ props.row.order_id.slice(0, 8) }}</router-link
            >
          </q-td>
        </template>
        <template #body-cell-status="props">
          <q-td :props="props">
            <div class="row items-center q-gutter-xs">
              <StatusTag
                :label="props.row.status_name || props.row.status_code || '—'"
                :tone="statusTone(props.row.status_code)"
                :icon="toneIcon(statusTone(props.row.status_code))"
              />
              <!-- Left before the payment (earlier versions): nothing more moves. -->
              <StatusTag
                v-if="props.row.order_unpaid"
                tone="warn"
                icon="ph:warning"
                :label="$t('shipping.order_unpaid')"
              />
              <!-- Order cancelled or refunded: parcel to recover, then cancel. -->
              <StatusTag
                v-if="isOrderEnded(props.row.order_status)"
                tone="danger"
                icon="ph:prohibit"
                :label="
                  $t('shipping.order_ended', { status: orderStatusLabel(props.row.order_status) })
                "
              />
            </div>
          </q-td>
        </template>
        <template #body-cell-ref="props">
          <q-td :props="props" class="font-mono">{{ props.row.tracking_ref || '—' }}</q-td>
        </template>
        <template #body-cell-actions="props">
          <q-td :props="props" align="right">
            <q-btn
              v-if="isOrderEnded(props.row.order_status) && !isTerminal(props.row)"
              flat
              dense
              no-caps
              color="negative"
              icon="ph:prohibit"
              :label="$t('shipping.cancel_shipment')"
              @click="cancelLeg(props.row.tracking_id, props.row.order_id)"
            />
            <q-btn
              flat
              dense
              no-caps
              icon="ph:path"
              :label="$t('shipping.route')"
              @click="openJourney(props.row)"
            />
            <q-btn
              flat
              dense
              no-caps
              icon="ph:truck"
              :label="$t('shipping.hand_over')"
              :disable="isTerminal(props.row) || isShipped(props.row) || props.row.order_unpaid"
              @click="openShipTracking(props.row)"
            >
              <q-tooltip max-width="320px">
                {{ $t('shipping.hand_over_tip') }}
              </q-tooltip>
            </q-btn>
            <q-btn
              flat
              dense
              no-caps
              icon="ph:skip-forward"
              :label="$t('shipping.next_leg')"
              :disable="isTerminal(props.row) || props.row.is_final_leg || props.row.order_unpaid"
              @click="advanceTrackingRow(props.row)"
            >
              <q-tooltip v-if="props.row.is_final_leg" max-width="280px">
                {{ $t('shipping.last_leg') }}
              </q-tooltip>
            </q-btn>
            <q-btn
              flat
              dense
              no-caps
              icon="ph:check-circle"
              :label="$t('shipping.deliver')"
              :disable="!props.row.can_deliver"
              @click="deliver(props.row)"
            >
              <q-tooltip v-if="deliverBlocker(props.row)" max-width="280px">
                {{ deliverBlocker(props.row) }}
              </q-tooltip>
            </q-btn>
          </q-td>
        </template>
        <template #no-data>
          <div class="full-width text-center text-subtle q-pa-md">{{ $t('shipping.none') }}</div>
        </template>
      </q-table>
    </section>

    <!-- Consolidations -->
    <section class="app-section" aria-labelledby="consolidations-title">
      <div class="app-section__head">
        <h2 id="consolidations-title" class="app-section__title">
          {{ $t('shipping.consolidations') }}
        </h2>
      </div>
      <q-table
        :rows="visibleConsolidations"
        :columns="consolidationColumns"
        row-key="id"
        flat
        bordered
        :rows-per-page-options="[0]"
        hide-pagination
        :loading="loading"
      >
        <template #body-cell-code="props">
          <q-td :props="props" class="font-mono">{{ props.row.consolidation_code }}</q-td>
        </template>
        <template #body-cell-status="props">
          <q-td :props="props">
            <div class="row items-center q-gutter-xs">
              <StatusTag
                :label="props.row.status_name || props.row.status_code || '—'"
                :tone="statusTone(props.row.status_code)"
                :icon="toneIcon(statusTone(props.row.status_code))"
              />
              <StatusTag
                v-if="props.row.ended_order_legs.length"
                tone="danger"
                icon="ph:prohibit"
                :label="$t('shipping.ended_legs', { n: props.row.ended_order_legs.length })"
              />
            </div>
          </q-td>
        </template>
        <template #body-cell-total_orders="props">
          <q-td :props="props" class="font-mono">{{ props.row.total_orders }}</q-td>
        </template>
        <template #body-cell-ref="props">
          <q-td :props="props" class="font-mono">{{ props.row.tracking_ref || '—' }}</q-td>
        </template>
        <template #body-cell-actions="props">
          <q-td :props="props" align="right">
            <!-- Parcels of cancelled orders that left with the lot: one by one. -->
            <q-btn
              v-if="props.row.ended_order_legs.length"
              flat
              dense
              no-caps
              color="negative"
              icon="ph:prohibit"
              :label="$t('shipping.cancel_shipment')"
            >
              <q-menu>
                <q-list dense style="max-width: 360px">
                  <q-item-label header class="text-caption">
                    {{ $t('shipping.ended_legs_hint') }}
                  </q-item-label>
                  <q-item v-for="leg in props.row.ended_order_legs" :key="leg.tracking_id">
                    <q-item-section>
                      <router-link
                        :to="`/orders/${leg.order_id}`"
                        class="admin-link font-mono"
                        :title="leg.order_id"
                        >#{{ leg.order_id.slice(0, 8) }}</router-link
                      >
                      <q-item-label caption>{{ orderStatusLabel(leg.order_status) }}</q-item-label>
                    </q-item-section>
                    <q-item-section side>
                      <q-btn
                        v-close-popup
                        flat
                        dense
                        no-caps
                        color="negative"
                        icon="ph:prohibit"
                        :label="$t('shipping.cancel_shipment')"
                        @click="cancelLeg(leg.tracking_id, leg.order_id)"
                      />
                    </q-item-section>
                  </q-item>
                </q-list>
              </q-menu>
            </q-btn>
            <q-btn
              flat
              dense
              no-caps
              icon="ph:truck"
              :label="$t('shipping.hand_over_all')"
              :disable="isTerminal(props.row) || isShipped(props.row)"
              @click="openShipConsolidation(props.row)"
            >
              <q-tooltip max-width="320px">
                {{ $t('shipping.hand_over_all_tip') }}
              </q-tooltip>
            </q-btn>
            <q-btn
              flat
              dense
              no-caps
              icon="ph:skip-forward"
              :label="$t('shipping.next_leg')"
              :disable="isTerminal(props.row) || props.row.to_customer"
              @click="advanceConsolidationRow(props.row)"
            />
            <q-btn
              flat
              dense
              no-caps
              icon="ph:check-circle"
              :label="$t('shipping.deliver')"
              :disable="isTerminal(props.row) || !props.row.can_deliver"
              @click="deliverConsolidationRow(props.row)"
            >
              <q-tooltip v-if="!isTerminal(props.row) && !props.row.can_deliver" max-width="280px">
                {{ $t('shipping.lot_last_only') }}
              </q-tooltip>
            </q-btn>
          </q-td>
        </template>
        <template #no-data>
          <div class="full-width text-center text-subtle q-pa-md">
            {{ $t('shipping.no_consolidation') }}
          </div>
        </template>
      </q-table>
    </section>

    <!-- Ship dialog (tracking ref) -->
    <q-dialog v-model="shipDialog">
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">{{ $t('shipping.hand_over_title') }}</h2>
        </q-card-section>
        <q-form @submit.prevent="submitShip">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
            <q-select
              v-model="shipCarrierId"
              :options="carrierOptions"
              :label="$t('shipping.carrier')"
              outlined
              dense
              emit-value
              map-options
            />
            <q-input
              v-model="shipRef"
              :label="$t('shipping.tracking')"
              :hint="$t('shipping.tracking_hint')"
              outlined
              dense
              autofocus
            />
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn flat no-caps :label="$t('common.cancel')" v-close-popup />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :label="$t('shipping.hand_over')"
              :loading="saving"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>

    <!-- Advance consolidation: keep or ungroup the lot -->
    <q-dialog v-model="ungroupDialog">
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">{{ $t('shipping.next_title') }}</h2>
          <p class="app-dialog__text">
            {{ $t('shipping.keep_q') }}
          </p>
        </q-card-section>
        <q-card-section>
          <q-option-group
            v-model="ungroupChoice"
            :options="[
              { label: $t('shipping.keep'), value: 'keep' },
              { label: $t('shipping.ungroup'), value: 'ungroup' },
            ]"
            color="primary"
          />
        </q-card-section>
        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn flat no-caps :label="$t('common.cancel')" v-close-popup />
          <q-btn
            color="primary"
            unelevated
            no-caps
            :label="$t('shipping.validate')"
            :loading="ungroupBusy"
            @click="submitAdvanceConsolidation"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>

    <!-- Journey dialog (parcours du colis) -->
    <q-dialog v-model="journeyDialog">
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">{{ $t('shipping.route_title') }}</h2>
          <p class="app-dialog__text">
            {{ $t('shipping.order') }}
            <span class="font-mono">#{{ journeyOrderId?.slice(0, 8) }}</span>
          </p>
        </q-card-section>
        <q-card-section>
          <AppNotice v-if="journeyError" tone="error" dense>{{ journeyError }}</AppNotice>
          <div v-else-if="journeyLoading" class="text-center q-pa-md">
            <q-spinner size="2em" />
          </div>
          <div v-else-if="journey.length === 0" class="text-subtle q-pa-md text-center">
            {{ $t('shipping.no_leg') }}
          </div>
          <q-timeline v-else layout="comfortable">
            <q-timeline-entry
              v-for="leg in journey"
              :key="leg.tracking_id"
              :title="$t('shipping.leg_title', { n: leg.sequence_order, path: legPath(leg) })"
              :subtitle="leg.route_name || ''"
              :icon="leg.is_current ? 'ph:crosshair' : 'ph:map-pin'"
            >
              <div class="row items-center q-gutter-sm">
                <StatusTag
                  :label="leg.status_name || leg.status_code || '—'"
                  :tone="legTone(leg)"
                  :icon="toneIcon(legTone(leg))"
                />
                <span v-if="leg.mode" class="text-caption text-muted">{{ leg.mode }}</span>
                <span v-if="leg.tracking_ref" class="text-caption"
                  >{{ $t('shipping.ref') }}
                  <span class="font-mono">{{ leg.tracking_ref }}</span></span
                >
                <StatusTag
                  v-if="leg.is_current"
                  tone="warn"
                  icon="ph:crosshair"
                  :label="$t('shipping.current')"
                />
                <q-btn
                  v-if="leg.can_cancel_by_hand"
                  flat
                  dense
                  no-caps
                  color="negative"
                  icon="ph:prohibit"
                  :label="$t('shipping.cancel_shipment')"
                  @click="cancelJourneyLeg(leg)"
                />
              </div>
            </q-timeline-entry>
          </q-timeline>
        </q-card-section>
        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn flat no-caps :label="$t('common.close')" v-close-popup />
        </q-card-actions>
      </q-card>
    </q-dialog>

    <!-- Create consolidation dialog -->
    <q-dialog v-model="createDialog">
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">{{ $t('shipping.new_consolidation') }}</h2>
          <p class="app-dialog__text">{{ $t('shipping.n_selected', { n: selected.length }) }}</p>
        </q-card-section>
        <q-form @submit.prevent="submitCreate">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
            <q-input
              v-model="createName"
              :label="$t('shipping.consolidation_name')"
              outlined
              dense
              autofocus
              :rules="[(v) => (!!v && v.trim().length > 0) || $t('shipping.name_rule')]"
            />
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn flat no-caps :label="$t('common.cancel')" v-close-popup />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :label="$t('shipping.create')"
              :loading="saving"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>
  </q-page>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { computed, ref, watch } from 'vue';
import { useQuasar } from 'quasar';
import type { QTableColumn } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import { toneIcon, type StatusTone } from '@app/ui/statusTone';
import PageHeader from '@/components/PageHeader.vue';
import HelpPanel, { type HelpItem } from '@/components/HelpPanel.vue';
import {
  addTrackings,
  advanceConsolidation,
  advanceTracking,
  cancelTracking,
  createConsolidation,
  deliverConsolidation,
  deliverTracking,
  getOrderJourney,
  getUngroupHint,
  isOrderEnded,
  listCarriers,
  listConsolidations,
  listPendingGrouping,
  shipConsolidation,
  shipTracking,
  type Carrier,
  type Consolidation,
  type JourneyLeg,
  type PendingTracking,
} from '@/api/shipping';
import { extractApiError } from '@/api/errors';
import { orderStatusLabel } from '@/api/orders';
import { useConfirm } from '@/composables/useConfirm';

const { t } = useI18n();
// Aide : le parcours d'un colis, étape par étape.
const helpItems = computed<HelpItem[]>(() => [
  { title: t('help.shipping_group_title'), text: t('help.shipping_group') },
  { title: t('help.shipping_hand_over_title'), text: t('help.shipping_hand_over') },
  { title: t('help.shipping_next_title'), text: t('help.shipping_next') },
  { title: t('help.shipping_deliver_title'), text: t('help.shipping_deliver') },
]);

const $q = useQuasar();

const pending = ref<PendingTracking[]>([]);
const consolidations = ref<Consolidation[]>([]);
const carriers = ref<Carrier[]>([]);
const selected = ref<PendingTracking[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);
const notice = ref<string | null>(null);
const saving = ref(false);
const dialogError = ref<string | null>(null);

const pendingColumns = computed<QTableColumn[]>(() => [
  { name: 'order', label: t('shipping.col_order'), field: 'order_id', align: 'left' },
  {
    name: 'sequence',
    label: t('shipping.col_leg'),
    field: 'sequence_order',
    align: 'left',
    format: (v: number) => t('shipping.leg_n', { n: v }),
  },
  { name: 'status', label: t('shipping.col_status'), field: 'status_code', align: 'left' },
  { name: 'ref', label: t('shipping.col_ref'), field: 'tracking_ref', align: 'left' },
  { name: 'actions', label: '', field: 'tracking_id', align: 'right' },
]);

const consolidationColumns = computed<QTableColumn[]>(() => [
  { name: 'name', label: t('shipping.col_name'), field: 'name', align: 'left' },
  { name: 'code', label: t('shipping.col_code'), field: 'consolidation_code', align: 'left' },
  { name: 'status', label: t('shipping.col_status'), field: 'status_code', align: 'left' },
  { name: 'total_orders', label: t('shipping.col_parcels'), field: 'total_orders', align: 'left' },
  { name: 'ref', label: t('shipping.col_ref'), field: 'tracking_ref', align: 'left' },
  { name: 'actions', label: '', field: 'id', align: 'right' },
]);

async function load() {
  loading.value = true;
  error.value = null;
  try {
    [pending.value, consolidations.value, carriers.value] = await Promise.all([
      listPendingGrouping(),
      listConsolidations(),
      listCarriers(),
    ]);
    selected.value = [];
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    loading.value = false;
  }
}

// --- Action gating (disable buttons once a leg is terminal/shipped) ---
// « cancelled »: cancelled with its order (backend), nothing left to do.
const TERMINAL_STATUS_CODES = ['completed', 'delivered', 'cancelled'];
function isTerminal(row: { status_code: string | null }): boolean {
  return TERMINAL_STATUS_CODES.includes(row.status_code ?? '');
}
function isShipped(row: { status_code: string | null }): boolean {
  return row.status_code === 'shipped';
}

/** Why « Livrer » is greyed out, null when it is not (or the leg is over). */
function deliverBlocker(row: PendingTracking): string | null {
  if (row.can_deliver || isTerminal(row)) return null;
  if (row.order_unpaid) return t('shipping.unpaid_blocked');
  return row.is_final_leg ? t('shipping.not_arrived') : t('shipping.last_only');
}
/** What a lot action did, and the unpaid orders' parcels it left aside. */
function withUnpaid(text: string, unpaid: number): string {
  return unpaid ? `${text} ${t('shipping.lot_unpaid', { n: unpaid })}` : text;
}

// Les tronçons/lots terminés sont masqués par défaut (toggle pour l'historique).
const showCompleted = ref(false);
const visiblePending = computed(() =>
  showCompleted.value ? pending.value : pending.value.filter((r) => !isTerminal(r)),
);
const visibleConsolidations = computed(() =>
  showCompleted.value ? consolidations.value : consolidations.value.filter((c) => !isTerminal(c)),
);
// A terminal leg (finished, or cancelled with its order) goes in no lot: shown
// with « Afficher les terminés », it cannot be selected for « Créer un lot ».
watch(selected, (rows) => {
  const groupable = rows.filter((r) => !isTerminal(r) && !r.order_unpaid);
  if (groupable.length !== rows.length) selected.value = groupable;
});

// --- Ship (tracking or consolidation) ---
const shipDialog = ref(false);
const shipRef = ref('');
const shipCarrierId = ref<string | null>(null);
const shipTarget = ref<{ type: 'tracking' | 'consolidation'; id: string } | null>(null);

const carrierOptions = computed<{ label: string; value: string | null }[]>(() => [
  { label: t('shipping.internal'), value: null },
  ...carriers.value.map((c) => ({ label: c.name, value: c.id })),
]);

function openShipTracking(row: PendingTracking) {
  dialogError.value = null;
  shipRef.value = row.tracking_ref ?? '';
  shipCarrierId.value = null;
  shipTarget.value = { type: 'tracking', id: row.tracking_id };
  shipDialog.value = true;
}

function openShipConsolidation(c: Consolidation) {
  dialogError.value = null;
  shipRef.value = c.tracking_ref ?? '';
  shipCarrierId.value = null;
  shipTarget.value = { type: 'consolidation', id: c.id };
  shipDialog.value = true;
}

async function submitShip() {
  if (!shipTarget.value) return;
  // Carrier and reference are both optional (self-managed shipments).
  const ref = shipRef.value.trim() || null;
  const carrierId = shipCarrierId.value;
  saving.value = true;
  dialogError.value = null;
  try {
    let unpaid = 0;
    if (shipTarget.value.type === 'tracking') {
      await shipTracking(shipTarget.value.id, ref, carrierId);
    } else {
      ({ unpaid } = await shipConsolidation(shipTarget.value.id, ref, carrierId));
    }
    shipDialog.value = false;
    notice.value = withUnpaid(t('shipping.handed_over'), unpaid);
    await load();
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('shipping.ship_failed');
  } finally {
    saving.value = false;
  }
}

async function deliver(row: PendingTracking) {
  error.value = null;
  try {
    await deliverTracking(row.tracking_id);
    notice.value = t('shipping.delivered');
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.op_failed');
  }
}

// --- Advance to next leg (tronçon suivant) ---
async function advanceTrackingRow(row: PendingTracking) {
  error.value = null;
  try {
    const res = await advanceTracking(row.tracking_id);
    notice.value = res.has_next ? t('shipping.next_leg_started') : t('shipping.journey_complete');
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.op_failed');
  }
}

// --- Cancel a parcel by hand (order cancelled or refunded, parcel recovered) ---
const { askWithReason } = useConfirm();

/** Resolves true when the leg was cancelled (or already was). */
async function askAndCancel(trackingId: string, orderId: string): Promise<boolean> {
  const reason = await askWithReason({
    title: t('shipping.cancel_shipment_title', { order: orderId.slice(0, 8) }),
    message: t('shipping.cancel_shipment_msg'),
    okLabel: t('shipping.cancel_shipment_ok'),
    destructive: true,
  });
  if (reason === null) return false;
  const cancelled = await cancelTracking(trackingId, reason.trim() || null);
  notice.value = cancelled ? t('shipping.shipment_cancelled') : t('shipping.already_cancelled');
  return true;
}

async function cancelLeg(trackingId: string, orderId: string) {
  error.value = null;
  try {
    if (await askAndCancel(trackingId, orderId)) await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('shipping.cancel_failed');
  }
}

async function cancelJourneyLeg(leg: JourneyLeg) {
  const orderId = journeyOrderId.value;
  if (!orderId) return;
  journeyError.value = null;
  try {
    if (!(await askAndCancel(leg.tracking_id, orderId))) return;
    journey.value = await getOrderJourney(orderId);
    await load();
  } catch (err) {
    journeyError.value = extractApiError(err) ?? t('shipping.cancel_failed');
  }
}

// --- Consolidation: advance (keep/ungroup popup) & deliver (forced ungroup) ---
const ungroupDialog = ref(false);
const ungroupTarget = ref<Consolidation | null>(null);
const ungroupChoice = ref<'keep' | 'ungroup'>('keep');
const ungroupBusy = ref(false);

async function advanceConsolidationRow(c: Consolidation) {
  ungroupTarget.value = c;
  ungroupChoice.value = 'keep';
  ungroupDialog.value = true;
  // Smart default: pre-select "Dégrouper" when the next leg is the last-leg or
  // the parcels diverge onto different legs.
  try {
    if (await getUngroupHint(c.id)) ungroupChoice.value = 'ungroup';
  } catch {
    // keep the default on error
  }
}

async function submitAdvanceConsolidation() {
  if (!ungroupTarget.value) return;
  ungroupBusy.value = true;
  error.value = null;
  try {
    const res = await advanceConsolidation(
      ungroupTarget.value.id,
      ungroupChoice.value === 'ungroup',
    );
    const counts = { advanced: res.advanced, total: res.total };
    notice.value = withUnpaid(
      res.regrouped_into
        ? t('shipping.lot_advanced_regrouped', { ...counts, code: res.regrouped_into })
        : res.not_grouped
          ? t('shipping.lot_advanced_not_grouped', counts)
          : t('shipping.lot_advanced', counts),
      res.unpaid,
    );
    ungroupDialog.value = false;
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.op_failed');
  } finally {
    ungroupBusy.value = false;
  }
}

function deliverConsolidationRow(c: Consolidation) {
  $q.dialog({
    title: t('shipping.deliver_batch'),
    message: t('shipping.deliver_batch_msg'),
    cancel: true,
    ok: { label: t('shipping.deliver'), color: 'positive' },
  }).onOk(() => {
    void (async () => {
      error.value = null;
      try {
        const res = await deliverConsolidation(c.id);
        notice.value = withUnpaid(t('shipping.lot_delivered', { n: res.delivered }), res.unpaid);
        await load();
      } catch (err) {
        error.value = extractApiError(err) ?? t('common.op_failed');
      }
    })();
  });
}

// --- Journey (parcours du colis) ---
const journeyDialog = ref(false);
const journey = ref<JourneyLeg[]>([]);
const journeyLoading = ref(false);
const journeyError = ref<string | null>(null);
const journeyOrderId = ref<string | null>(null);

const _legTones: Record<string, StatusTone> = {
  delivered: 'ok',
  completed: 'ok',
  cancelled: 'danger',
};
/** Livré ou terminé : ok ; annulé : danger ; en cours, expédié, en attente : neutre. */
function statusTone(code: string | null): StatusTone {
  return _legTones[code ?? ''] ?? 'neutral';
}
function legTone(leg: JourneyLeg): StatusTone {
  return statusTone(leg.status_code);
}
function legPath(leg: JourneyLeg): string {
  return `${leg.from_place ?? '?'} → ${leg.to_place ?? '?'}`;
}

async function openJourney(row: PendingTracking) {
  journeyOrderId.value = row.order_id;
  journey.value = [];
  journeyError.value = null;
  journeyLoading.value = true;
  journeyDialog.value = true;
  try {
    journey.value = await getOrderJourney(row.order_id);
  } catch (err) {
    journeyError.value = extractApiError(err) ?? t('shipping.route_failed');
  } finally {
    journeyLoading.value = false;
  }
}

// --- Create consolidation from selection ---
const createDialog = ref(false);
const createName = ref('');

function openCreate() {
  dialogError.value = null;
  createName.value = '';
  createDialog.value = true;
}

async function submitCreate() {
  if (!createName.value.trim() || selected.value.length === 0) return;
  // A consolidation groups trackings of a single route.
  const routeIds = new Set(selected.value.map((t) => t.route_id));
  if (routeIds.size > 1) {
    dialogError.value = t('shipping.same_leg');
    return;
  }
  const first = selected.value[0];
  if (!first) return;
  saving.value = true;
  dialogError.value = null;
  try {
    const consolidation = await createConsolidation({
      route_id: first.route_id,
      name: createName.value.trim(),
    });
    await addTrackings(
      consolidation.id,
      selected.value.map((t) => t.tracking_id),
    );
    createDialog.value = false;
    notice.value = t('shipping.created');
    await load();
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.create_failed');
  } finally {
    saving.value = false;
  }
}

void load();
</script>
