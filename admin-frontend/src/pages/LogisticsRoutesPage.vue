<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('logistics.title')" :hint="$t('logistics.hint')">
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

    <div v-if="error || notice" class="admin-notices">
      <AppNotice v-if="error" tone="error" dense>{{ error }}</AppNotice>
      <AppNotice v-if="notice" tone="success" dense>{{ notice }}</AppNotice>
    </div>

    <!-- Aide : les trois notions de l'écran et ce qui se règle ailleurs. -->
    <HelpPanel :title="$t('logistics.help_title')" :items="helpItems" storage-key="logistics">
      {{ $t('logistics.help_modes') }}
      <router-link to="/delivery-modes" class="admin-link">{{
        $t('layout.nav.delivery_modes')
      }}</router-link>
    </HelpPanel>

    <div class="admin-toolbar">
      <q-btn-toggle
        v-model="view"
        no-caps
        unelevated
        toggle-color="primary"
        :options="viewOptions"
        data-testid="logistics-view"
      />
    </div>

    <!-- Zones de livraison : l'arbre géographique (pays → région → île →
         commune) qui porte les codes postaux et la desserte des modes. -->
    <section v-if="view === 'zones'" class="app-section" aria-labelledby="zones-title">
      <div class="app-section__head">
        <h2 id="zones-title" class="app-section__title">{{ $t('logistics.zones_title') }}</h2>
        <p class="app-section__hint">{{ $t('logistics.zones_section_hint') }}</p>
        <div class="app-section__action row no-wrap" style="gap: 8px">
          <ColumnChooser
            :options="zoneView.options.value"
            :hidden="zoneView.hidden.value"
            @toggle="zoneView.setHidden"
            @reset="zoneView.reset"
          />
          <q-btn
            color="primary"
            unelevated
            no-caps
            icon="ph:plus"
            :label="$t('logistics.new_zone')"
            @click="openPlaceCreate('zone')"
          />
        </div>
      </div>
      <q-table
        :rows="zoneRows"
        :columns="zoneColumns"
        :visible-columns="zoneView.visibleColumns.value"
        row-key="id"
        flat
        bordered
        dense
        :rows-per-page-options="[0]"
        hide-pagination
        :loading="loading"
        @row-click="onZoneClick"
      >
        <template #body-cell-name="props">
          <q-td :props="props">
            <span :style="{ paddingLeft: `${placeDepth(props.row) * 20}px` }">
              <q-icon
                v-if="placeDepth(props.row) > 0"
                name="ph:arrow-elbow-down-right"
                size="14px"
                class="text-subtle q-mr-xs"
              /><RowLink :title="props.row.name" @open="openPlaceEdit(props.row)">{{
                props.row.name
              }}</RowLink>
            </span>
          </q-td>
        </template>
        <template #body-cell-type="props">
          <q-td :props="props">{{ placeTypeLabel(props.row.type) }}</q-td>
        </template>
        <template #body-cell-code="props">
          <q-td :props="props" class="font-mono">{{ props.row.code ?? '' }}</q-td>
        </template>
        <template #body-cell-actions="props">
          <q-td :props="props" class="table-actions-cell">
            <RowActionsMenu>
              <RowAction
                icon="ph:pencil-simple"
                :label="$t('common.edit')"
                @click="openPlaceEdit(props.row)"
              />
            </RowActionsMenu>
          </q-td>
        </template>
        <template #no-data>
          <div class="full-width text-center text-subtle q-pa-md">
            {{ $t('logistics.no_zone') }}
          </div>
        </template>
      </q-table>
    </section>

    <!-- Lieux logistiques : entrepôts, boutiques, ports, fournisseurs… -->
    <section v-if="view === 'places'" class="app-section" aria-labelledby="places-title">
      <div class="app-section__head">
        <h2 id="places-title" class="app-section__title">{{ $t('logistics.places') }}</h2>
        <p class="app-section__hint">
          {{ $t('logistics.places_hint') }}
        </p>
        <div class="app-section__action row no-wrap" style="gap: 8px">
          <ColumnChooser
            :options="placeView.options.value"
            :hidden="placeView.hidden.value"
            @toggle="placeView.setHidden"
            @reset="placeView.reset"
          />
          <q-btn
            color="primary"
            unelevated
            no-caps
            icon="ph:plus"
            :label="$t('logistics.new_place')"
            @click="openPlaceCreate('node')"
          />
        </div>
      </div>
      <q-table
        :rows="nodeRows"
        :columns="placeColumns"
        :visible-columns="placeView.visibleColumns.value"
        row-key="id"
        flat
        bordered
        dense
        :rows-per-page-options="[0]"
        hide-pagination
        :loading="loading"
        @row-click="onPlaceClick"
      >
        <template #body-cell-name="props">
          <q-td :props="props">
            <RowLink :title="props.row.name" @open="openPlaceEdit(props.row)">
              {{ props.row.name }}
            </RowLink>
            <div v-if="props.row.code" class="text-caption text-muted font-mono">
              {{ props.row.code }}
            </div>
          </q-td>
        </template>
        <template #body-cell-type="props">
          <q-td :props="props">{{ placeTypeLabel(props.row.type) }}</q-td>
        </template>
        <template #body-cell-location="props">
          <q-td :props="props">
            <div>{{ placeLocality(props.row) || '—' }}</div>
            <div v-if="props.row.parent_id" class="text-caption text-muted">
              {{ $t('logistics.in_zone', { zone: placeName(props.row.parent_id) }) }}
            </div>
          </q-td>
        </template>
        <template #body-cell-roles="props">
          <q-td :props="props">
            <div class="place-roles">
              <StatusTag
                v-for="tag in placeTags(props.row)"
                :key="tag.key"
                :label="tag.label"
                :tone="tag.tone"
                :icon="tag.icon"
              />
              <span v-if="placeTags(props.row).length === 0">—</span>
            </div>
          </q-td>
        </template>
        <template #body-cell-actions="props">
          <q-td :props="props" class="table-actions-cell">
            <RowActionsMenu :loading="busyPlaceId === props.row.id">
              <RowAction
                icon="ph:pencil-simple"
                :label="$t('common.edit')"
                @click="openPlaceEdit(props.row)"
              />
              <RowAction
                v-if="props.row.is_warehouse && !props.row.is_main_warehouse"
                icon="ph:star"
                :label="$t('logistics.make_main')"
                :disable="busyPlaceId === props.row.id"
                data-testid="place-make-main"
                @click="makeMainWarehouse(props.row)"
              />
            </RowActionsMenu>
          </q-td>
        </template>
        <template #no-data>
          <div class="full-width text-center text-subtle q-pa-md">
            {{ $t('logistics.no_place') }}
          </div>
        </template>
      </q-table>
    </section>

    <!-- Trajets -->
    <section v-if="view === 'routes'" class="app-section" aria-labelledby="routes-title">
      <div class="app-section__head">
        <h2 id="routes-title" class="app-section__title">{{ $t('logistics.routes') }}</h2>
        <p class="app-section__hint">
          {{ $t('logistics.routes_hint') }}
        </p>
        <div class="app-section__action row no-wrap" style="gap: 8px">
          <ColumnChooser
            :options="routeView.options.value"
            :hidden="routeView.hidden.value"
            @toggle="routeView.setHidden"
            @reset="routeView.reset"
          />
          <q-btn
            flat
            no-caps
            icon="ph:package"
            :label="$t('logistics.new_delivery_mode')"
            @click="openDeliveryCreate"
          />
          <q-btn
            color="primary"
            unelevated
            no-caps
            icon="ph:plus"
            :label="$t('logistics.new_route')"
            :disable="places.length < 2"
            @click="openRouteCreate"
          />
        </div>
      </div>
      <q-table
        :rows="routes"
        :columns="routeColumns"
        :visible-columns="routeView.visibleColumns.value"
        row-key="id"
        flat
        bordered
        dense
        :rows-per-page-options="[0]"
        hide-pagination
        :loading="loading"
        @row-click="onRouteClick"
      >
        <template #body-cell-name="props">
          <q-td :props="props" class="cell-wrap">
            <RowLink :title="props.row.name" @open="openRouteEdit(props.row)">
              {{ props.row.name }}
            </RowLink>
            <div class="text-caption text-muted">{{ routeTransportSummary(props.row) }}</div>
          </q-td>
        </template>
        <template #body-cell-path="props">
          <q-td :props="props" class="cell-wrap">
            {{ placeName(props.row.from_place_id) }}
            <q-icon name="ph:arrow-right" size="14px" class="text-subtle" />
            {{ placeName(props.row.to_place_id) }}
          </q-td>
        </template>
        <template #body-cell-tariff="props">
          <q-td :props="props">
            <div class="font-mono">{{ routePriceSummary(props.row) }}</div>
            <div v-if="props.row.free_shipping_threshold" class="text-caption text-muted">
              {{ $t('logistics.free_ge', { amount: props.row.free_shipping_threshold }) }}
            </div>
          </q-td>
        </template>
        <template #body-cell-customer="props">
          <q-td :props="props">
            <StatusTag
              v-if="props.row.is_to_customer && props.row.last_leg_delivery_type"
              :label="deliveryTypeLabel(props.row.last_leg_delivery_type, t)"
              tone="ok"
              icon="ph:package"
            />
            <StatusTag
              v-else-if="props.row.is_to_customer"
              :label="$t('logistics.tag_final')"
              tone="neutral"
            />
            <span v-else>—</span>
          </q-td>
        </template>
        <template #body-cell-actions="props">
          <q-td :props="props" class="table-actions-cell">
            <RowActionsMenu>
              <RowAction
                icon="ph:pencil-simple"
                :label="$t('common.edit')"
                @click="openRouteEdit(props.row)"
              />
            </RowActionsMenu>
          </q-td>
        </template>
        <template #no-data>
          <div class="full-width text-center text-subtle q-pa-md">
            {{ $t('logistics.no_route') }}
          </div>
        </template>
      </q-table>
    </section>

    <!-- Place dialog -->
    <q-dialog
      :model-value="placeDialog"
      :persistent="placeGuard.persistent.value"
      @update:model-value="placeGuard.onToggle"
    >
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">
            {{
              placeKind === 'zone'
                ? placeEditId
                  ? $t('logistics.edit_zone')
                  : $t('logistics.new_zone')
                : placeEditId
                  ? $t('logistics.edit_place')
                  : $t('logistics.new_place_title')
            }}
          </h2>
        </q-card-section>
        <q-form @submit.prevent="submitPlace">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
            <q-input
              v-model="placeForm.name"
              :label="$t('logistics.name')"
              outlined
              dense
              bottom-slots
              :rules="req"
            />
            <q-select
              v-model="placeForm.type"
              :options="placeKind === 'zone' ? zoneTypeOptions : nodeTypeOptions"
              :label="$t('logistics.type')"
              outlined
              dense
              bottom-slots
              emit-value
              map-options
              :rules="req"
            />
            <q-select
              v-model="placeForm.parent_id"
              :options="parentOptions"
              :label="$t('logistics.parent')"
              outlined
              dense
              bottom-slots
              emit-value
              map-options
              clearable
              :hint="
                placeKind === 'zone'
                  ? $t('logistics.parent_hint_zone')
                  : $t('logistics.parent_hint_node')
              "
            />
            <q-input
              v-model="placeForm.code"
              :label="placeKind === 'zone' ? $t('logistics.code_zone') : $t('logistics.code')"
              outlined
              dense
              bottom-slots
            />
            <div class="row" style="gap: 8px">
              <q-input
                v-if="placeKind === 'node'"
                v-model="placeForm.city"
                :label="$t('logistics.city')"
                outlined
                dense
                bottom-slots
                class="col"
              />
              <q-select
                v-model="placeForm.country"
                :options="filteredCountryOptions"
                :label="$t('logistics.country')"
                outlined
                dense
                bottom-slots
                emit-value
                map-options
                use-input
                input-debounce="0"
                clearable
                class="col"
                @filter="filterCountries"
              />
            </div>
            <template v-if="!isGeoType(placeForm.type)">
              <q-input
                v-model="placeForm.address_line1"
                :label="$t('logistics.address1')"
                outlined
                dense
                bottom-slots
                :hint="$t('logistics.address_hint')"
              />
              <div class="row" style="gap: 8px">
                <q-input
                  v-model="placeForm.address_line2"
                  :label="$t('logistics.address2')"
                  outlined
                  dense
                  bottom-slots
                  class="col"
                />
                <q-input
                  v-model="placeForm.postal_code"
                  :label="$t('logistics.postcode')"
                  outlined
                  dense
                  bottom-slots
                  class="col-4"
                />
              </div>
            </template>
            <q-select
              v-if="isGeoType(placeForm.type)"
              v-model="placePostalCodes"
              :label="$t('logistics.postcodes')"
              outlined
              dense
              bottom-slots
              multiple
              use-chips
              use-input
              input-debounce="0"
              new-value-mode="add-unique"
              hide-dropdown-icon
              :options="[]"
              :hint="$t('logistics.postcodes_hint')"
            />
            <template v-if="placeKind === 'node'">
              <q-toggle v-model="placeForm.is_warehouse" :label="$t('logistics.warehouse')" />
              <q-toggle v-model="placeForm.customs_clearance" :label="$t('logistics.clearance')" />
              <q-input
                v-if="placeForm.customs_clearance"
                v-model="placeForm.customs_declaration_fee"
                :label="$t('logistics.declaration_fee', { currency: shopConfig.currency })"
                type="number"
                min="0"
                step="0.01"
                outlined
                dense
                bottom-slots
                :hint="$t('logistics.declaration_fee_hint')"
                data-testid="place-declaration-fee"
              />
              <q-select
                v-model="placeForm.customs_regime"
                :options="customsRegimeOptions"
                :label="$t('logistics.regime')"
                outlined
                dense
                bottom-slots
                emit-value
                map-options
                :hint="$t('logistics.regime_hint')"
              />
              <q-toggle v-model="placeForm.dropship_enabled" :label="$t('logistics.dropship')" />
            </template>
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn flat no-caps :label="$t('common.cancel')" @click="placeGuard.requestClose()" />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :label="placeEditId ? $t('common.save') : $t('common.create')"
              :loading="saving"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>

    <!-- Route dialog : tronçons logistiques. Les modes de livraison client
         (tronçon final typé) passent par DeliveryModeDialog. -->
    <q-dialog
      :model-value="routeDialog"
      :persistent="routeGuard.persistent.value"
      @update:model-value="routeGuard.onToggle"
    >
      <q-card class="app-dialog app-dialog--wide">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">
            {{ routeEditId ? $t('logistics.edit_route') : $t('logistics.new_route_title') }}
          </h2>
        </q-card-section>
        <q-form @submit.prevent="submitRoute">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>
            <q-input
              v-model="routeForm.name"
              :label="$t('logistics.route_name')"
              outlined
              dense
              bottom-slots
              :rules="req"
            />
            <div class="row" style="gap: 8px">
              <q-select
                v-model="routeForm.from_place_id"
                :options="placeOptions"
                :label="$t('logistics.from')"
                outlined
                dense
                bottom-slots
                emit-value
                map-options
                class="col"
                :rules="req"
              />
              <q-select
                v-model="routeForm.to_place_id"
                :options="placeOptions"
                :label="$t('logistics.to')"
                outlined
                dense
                bottom-slots
                emit-value
                map-options
                class="col"
                :rules="req"
              />
            </div>
            <div class="row" style="gap: 8px">
              <q-select
                v-model="routeForm.mode"
                :options="modeOptions"
                :label="$t('logistics.mode')"
                outlined
                dense
                bottom-slots
                emit-value
                map-options
                class="col"
                :rules="req"
              />
              <!-- A route to the customer is never an import route. -->
              <q-select
                v-if="!routeForm.is_to_customer"
                v-model="routeForm.service_level"
                :options="serviceLevelOptions"
                :label="$t('logistics.service')"
                outlined
                dense
                bottom-slots
                emit-value
                map-options
                clearable
                class="col"
              />
            </div>
            <q-input
              v-model="routeForm.customer_label"
              :label="$t('logistics.customer_label')"
              outlined
              dense
              bottom-slots
            />
            <div class="row" style="gap: 8px">
              <q-input
                v-model.number="routeForm.eta_days"
                :label="$t('logistics.eta')"
                type="number"
                outlined
                dense
                bottom-slots
                class="col"
              />
              <q-input
                v-model="routeForm.price_per_kg"
                :label="$t('logistics.per_kg', { currency: shopConfig.currency })"
                type="number"
                step="0.01"
                outlined
                dense
                bottom-slots
                class="col"
              />
              <q-input
                v-model="routeForm.base_price"
                :label="$t('logistics.flat', { currency: shopConfig.currency })"
                type="number"
                step="0.01"
                outlined
                dense
                bottom-slots
                class="col"
              />
            </div>
            <!-- Fret au poids réel, ou au plus élevé du poids et du volume
                 (un tarif maritime au m³ / à la tonne) : le prix au m³ se
                 saisit ici, il donne le prix au kg (÷ kg comptés par m³).
                 Seul le prix d'un article importé compte le volume : le
                 réglage n'est proposé que sur une route d'import. -->
            <div v-if="isImportRouteForm" class="row" style="gap: 8px">
              <q-select
                v-model="routeForm.billing_basis"
                :options="billingBasisOptions"
                :label="$t('logistics.billing_basis')"
                outlined
                dense
                bottom-slots
                emit-value
                map-options
                class="col"
                data-testid="route-billing-basis"
              />
              <template v-if="routeForm.billing_basis === 'volumetric_max'">
                <q-input
                  v-model="routeForm.dim_factor"
                  :label="$t('logistics.dim_factor')"
                  :placeholder="String(defaultDimFactor)"
                  :hint="$t('logistics.dim_factor_hint', { kg: defaultDimFactor })"
                  type="number"
                  step="1"
                  min="1"
                  outlined
                  dense
                  bottom-slots
                  class="col"
                  data-testid="route-dim-factor"
                />
                <q-input
                  v-model="pricePerM3"
                  :label="$t('logistics.per_m3', { currency: shopConfig.currency })"
                  :hint="$t('logistics.per_m3_hint')"
                  type="number"
                  step="1"
                  min="0"
                  outlined
                  dense
                  bottom-slots
                  class="col"
                  data-testid="route-price-per-m3"
                />
              </template>
            </div>
            <AppNotice
              v-if="isImportRouteForm && billingExample"
              tone="info"
              class="q-mb-sm"
              data-testid="route-billing-example"
            >
              {{ billingExample }}
            </AppNotice>
            <!-- Route d'import : le forfait par expédition est partagé par les
                 commandes du départ ; il est réparti au kilo facturé, sur le
                 poids d'un départ au seuil (décision du 18/11/2026). -->
            <template v-if="routeForm.service_level && !routeForm.is_to_customer">
              <q-input
                v-model="routeForm.import_fixed_basis_kg"
                :label="$t('logistics.fixed_basis_kg')"
                type="number"
                step="1"
                min="0"
                outlined
                dense
                bottom-slots
                data-testid="route-fixed-basis"
                :hint="$t('logistics.fixed_basis_hint')"
              />
              <AppNotice
                v-if="importRatePreview"
                :tone="importRatePreview.warn ? 'warning' : 'info'"
                class="q-mb-sm"
                data-testid="route-fixed-preview"
              >
                {{ importRatePreview.text }}
              </AppNotice>
            </template>
            <!-- An import route bills by its price per kg and its fixed cost
                 only: neither bands nor a free threshold. -->
            <WeightBandsEditor
              v-if="!isImportRouteForm"
              v-model="routeBands"
              :currency="shopConfig.currency"
            />
            <q-input
              v-if="!isImportRouteForm"
              v-model="routeForm.free_shipping_threshold"
              :label="$t('logistics.free_from', { currency: shopConfig.currency })"
              type="number"
              step="0.01"
              outlined
              dense
              bottom-slots
              clearable
              :hint="$t('logistics.free_hint')"
            />
            <!-- Tronçon final non proposé au checkout (ex. fournisseur en
                 dropshipping → client) : il n'a pas de mode de livraison. -->
            <q-toggle v-model="routeForm.is_to_customer" :label="$t('logistics.final_untyped')" />
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn flat no-caps :label="$t('common.cancel')" @click="routeGuard.requestClose()" />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :label="routeEditId ? $t('common.save') : $t('common.create')"
              :loading="saving"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>

    <DeliveryModeDialog
      v-model="deliveryDialog"
      :route="deliveryEditing"
      :places="places"
      :routes="routes"
      @saved="onDeliverySaved"
      @place-created="load"
    />
  </q-page>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { useShopConfigStore } from '@/stores/shopConfig';
import { computed, onMounted, reactive, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import type { QTableColumn } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import { countryOptions, type CountryOption } from '@app/utils';
import PageHeader from '@/components/PageHeader.vue';
import HelpPanel, { type HelpItem } from '@/components/HelpPanel.vue';
import ColumnChooser from '@/components/table/ColumnChooser.vue';
import RowAction from '@/components/table/RowAction.vue';
import RowActionsMenu from '@/components/table/RowActionsMenu.vue';
import RowLink from '@/components/table/RowLink.vue';
import { useColumnChooser, useRowOpen } from '@/composables/useTableView';
import DeliveryModeDialog from '@/components/DeliveryModeDialog.vue';
import WeightBandsEditor from '@/components/WeightBandsEditor.vue';
import {
  createPlace,
  createRoute,
  getPlacePostalCodes,
  listPlaces,
  listRoutes,
  setPlacePostalCodes,
  updatePlace,
  updateRoute,
  type Place,
  type ShippingRoute,
  setMainWarehouse,
} from '@/api/logistics';
import { deliveryTypeLabel } from '@/utils/deliveryModes';
import { bandRows, bandsPayload, type BandRow } from '@/utils/weightBands';
import { extractApiError } from '@/api/errors';
import { useDialogGuard, useFormSnapshot } from '@/composables/useUnsavedGuard';

const { t } = useI18n();
const shopConfig = useShopConfigStore();

const places = ref<Place[]>([]);
const routes = ref<ShippingRoute[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);
const notice = ref<string | null>(null);
const saving = ref(false);
const dialogError = ref<string | null>(null);

const req = [
  (v: string | number | null | undefined) =>
    (v !== null && v !== undefined && String(v).length > 0) || t('common.required'),
];

// Sélecteur pays ISO (PF/FR épinglés), filtrable à la saisie.
const allCountryOptions = countryOptions();
const filteredCountryOptions = ref<CountryOption[]>(allCountryOptions);
function filterCountries(val: string, update: (fn: () => void) => void) {
  update(() => {
    const needle = val.trim().toLowerCase();
    filteredCountryOptions.value = needle
      ? allCountryOptions.filter((o) => o.label.toLowerCase().includes(needle))
      : allCountryOptions;
  });
}

// Zones (desserte, codes postaux) et lieux (nœuds physiques) partagent le
// modèle Place mais pas l'écran : deux listes, deux formulaires.
const zoneTypeOptions = computed(() => [
  { label: t('logistics.pt_country'), value: 'country' },
  { label: t('logistics.pt_region'), value: 'region' },
  { label: t('logistics.pt_island'), value: 'island' },
  { label: t('logistics.pt_municipality'), value: 'municipality' },
]);
const nodeTypeOptions = computed(() => [
  { label: t('logistics.pt_warehouse'), value: 'warehouse' },
  { label: t('logistics.pt_shop'), value: 'shop' },
  { label: t('logistics.pt_airport'), value: 'airport' },
  { label: t('logistics.pt_port'), value: 'seaport' },
  { label: t('logistics.pt_supplier'), value: 'supplier' },
  { label: t('logistics.pt_address'), value: 'address' },
]);
function placeTypeLabel(type: string): string {
  return (
    [...zoneTypeOptions.value, ...nodeTypeOptions.value].find((o) => o.value === type)?.label ??
    type
  );
}

// Vue affichée (Trajets / Lieux / Zones), mémorisée dans l'URL.
type LogisticsView = 'routes' | 'places' | 'zones';
/** How a route bills its freight (`route_metadata.billing_basis`). */
type BillingBasis = 'volumetric_max' | 'actual_weight';
const VIEWS: LogisticsView[] = ['routes', 'places', 'zones'];
const currentRoute = useRoute();
const router = useRouter();
const view = computed<LogisticsView>({
  get: () => {
    const q = currentRoute.query.view;
    return typeof q === 'string' && (VIEWS as string[]).includes(q)
      ? (q as LogisticsView)
      : 'routes';
  },
  set: (value) => {
    void router.replace({ query: { ...currentRoute.query, view: value } });
  },
});
const viewOptions = computed(() => [
  { label: t('logistics.view_routes', { n: routes.value.length }), value: 'routes' },
  { label: t('logistics.view_places', { n: nodeRows.value.length }), value: 'places' },
  { label: t('logistics.view_zones', { n: zoneRows.value.length }), value: 'zones' },
]);

// Aide : les trois notions de l'écran.
const helpItems = computed<HelpItem[]>(() =>
  [
    { key: 'zones', icon: 'ph:map-trifold' },
    { key: 'places', icon: 'ph:warehouse' },
    { key: 'routes', icon: 'ph:path' },
  ].map(({ key, icon }) => ({
    icon,
    title: t(`logistics.help_${key}_title`),
    text: t(`logistics.help_${key}`),
  })),
); // Zones géographiques : forment l'arbre de desserte + portent les codes postaux.
const GEO_TYPES = ['country', 'region', 'island', 'municipality'];
function isGeoType(type: string): boolean {
  return GEO_TYPES.includes(type);
}
const modeOptions = computed(() => [
  { label: t('logistics.m_air'), value: 'air' },
  { label: t('logistics.m_sea'), value: 'sea' },
  { label: t('logistics.m_road'), value: 'road' },
  { label: t('logistics.m_pickup'), value: 'pickup' },
]);
const serviceLevelOptions = computed(() => [
  { label: t('logistics.s_fast'), value: 'rapide' },
  { label: t('logistics.s_eco'), value: 'economique' },
  { label: t('logistics.s_green'), value: 'ecologique' },
]);
function serviceLevelLabel(level: string | null): string {
  if (!level) return '—';
  return serviceLevelOptions.value.find((o) => o.value === level)?.label ?? level;
}
function modeLabel(mode: string): string {
  return modeOptions.value.find((o) => o.value === mode)?.label ?? mode;
}
const placeById = computed(() => new Map(places.value.map((p) => [p.id, p])));
const placeOptions = computed(() =>
  places.value.map((p) => ({ label: `${p.name}${p.code ? ` (${p.code})` : ''}`, value: p.id })),
);
// Zones candidates comme parent ou comme desserte (pas les nœuds opérationnels),
// libellées avec leur chaîne parente pour lever les ambiguïtés.
const geoPlaceOptions = computed(() =>
  places.value
    .filter((p) => isGeoType(p.type))
    .map((p) => ({ label: placePathLabel(p), value: p.id }))
    .sort((a, b) => a.label.localeCompare(b.label)),
);
// Le parent d'un lieu peut être n'importe quelle zone géo (une boutique a pour
// parent sa commune/île) — on exclut le lieu lui-même à l'édition.
const parentOptions = computed(() =>
  geoPlaceOptions.value.filter((o) => o.value !== placeEditId.value),
);
function placeName(id: string): string {
  return placeById.value.get(id)?.name ?? id.slice(0, 8);
}
function placePathLabel(place: Place): string {
  const parts = [place.name];
  let current = place;
  for (let depth = 0; depth < 6; depth += 1) {
    const parent = current.parent_id ? placeById.value.get(current.parent_id) : undefined;
    if (!parent) break;
    parts.push(parent.name);
    current = parent;
  }
  return parts.join(' ‹ ');
}

// Zones triées selon l'arbre (pays, puis ses régions, puis leurs îles…).
function placeDepth(place: Place): number {
  let depth = 0;
  let current = place;
  while (current.parent_id && depth < 10) {
    const parent = placeById.value.get(current.parent_id);
    if (!parent) break;
    depth += 1;
    current = parent;
  }
  return depth;
}
function rootPath(place: Place): string {
  return placePathLabel(place).split(' ‹ ').reverse().join(' › ');
}
const zoneRows = computed(() =>
  places.value
    .filter((p) => isGeoType(p.type))
    .sort((a, b) => rootPath(a).localeCompare(rootPath(b))),
);
const nodeRows = computed(() => places.value.filter((p) => !isGeoType(p.type)));
const zoneColumns = computed<QTableColumn[]>(() => [
  { name: 'name', label: t('logistics.col_name'), field: 'name', align: 'left', required: true },
  { name: 'type', label: t('logistics.col_type'), field: 'type', align: 'left' },
  { name: 'code', label: t('logistics.col_code'), field: 'code', align: 'left' },
  { name: 'country', label: t('logistics.col_country'), field: 'country', align: 'left' },
  { name: 'actions', label: '', field: 'id', align: 'right', required: true },
]);
// The country is hidden by default: the tree starts at the country, every
// zone sits under its own.
const zoneView = useColumnChooser('logistics-zones', zoneColumns, { hidden: ['country'] });
/** The whole row opens the edit form (zones and places share it). */
const onZoneClick = useRowOpen<Place>((row) => openPlaceEdit(row));

// Cinq colonnes : code sous le nom, zone sous la ville, et les rôles du
// lieu (entrepôt, douane, origine, dropshipping) réunis en étiquettes — le
// tableau tient sans défilement horizontal.
const placeColumns = computed<QTableColumn[]>(() => [
  { name: 'name', label: t('logistics.col_name'), field: 'name', align: 'left', required: true },
  { name: 'type', label: t('logistics.col_type'), field: 'type', align: 'left' },
  { name: 'location', label: t('logistics.col_location'), field: 'city', align: 'left' },
  { name: 'roles', label: t('logistics.col_roles'), field: 'is_warehouse', align: 'left' },
  { name: 'actions', label: '', field: 'id', align: 'right', required: true },
]);
const placeView = useColumnChooser('logistics-places', placeColumns);
const onPlaceClick = useRowOpen<Place>((row) => openPlaceEdit(row));

const customsRegimeOptions = computed(() => [
  { label: t('logistics.r_auto'), value: null },
  { label: t('logistics.r_local'), value: 'domestic' },
  { label: t('logistics.r_import'), value: 'import' },
]);

function placeLocality(p: Place): string {
  return [p.city, p.country].filter((v): v is string => !!v).join(', ');
}

interface PlaceTag {
  key: string;
  label: string;
  tone: 'ok' | 'neutral';
  icon?: string;
}
function placeTags(p: Place): PlaceTag[] {
  const tags: PlaceTag[] = [];
  if (p.is_main_warehouse) {
    tags.push({ key: 'main', label: t('logistics.main'), tone: 'ok', icon: 'ph:star' });
  } else if (p.is_warehouse) {
    tags.push({ key: 'warehouse', label: t('logistics.pt_warehouse'), tone: 'neutral' });
  }
  if (p.customs_clearance) {
    tags.push({ key: 'customs', label: t('logistics.tag_customs'), tone: 'neutral' });
  }
  if (p.customs_regime === 'domestic') {
    tags.push({ key: 'regime', label: t('logistics.tag_local'), tone: 'neutral' });
  } else if (p.customs_regime === 'import') {
    tags.push({ key: 'regime', label: t('logistics.tag_import'), tone: 'neutral' });
  }
  if (p.dropship_enabled) {
    tags.push({ key: 'dropship', label: t('logistics.tag_dropship'), tone: 'neutral' });
  }
  return tags;
}

const busyPlaceId = ref<string | null>(null);

async function makeMainWarehouse(p: Place) {
  error.value = null;
  busyPlaceId.value = p.id;
  try {
    await setMainWarehouse(p.id);
    notice.value = t('logistics.main_set', { name: p.name });
    await load();
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.op_failed');
  } finally {
    busyPlaceId.value = null;
  }
}
// Cinq colonnes : transport, service et délai sous le nom, franco sous le
// tarif, et
// le rôle client (mode de livraison ou tronçon final) en étiquette — le
// tableau tient sans défilement horizontal.
const routeColumns = computed<QTableColumn[]>(() => [
  { name: 'name', label: t('logistics.col_name'), field: 'name', align: 'left', required: true },
  { name: 'path', label: t('logistics.col_path'), field: 'from_place_id', align: 'left' },
  { name: 'tariff', label: t('logistics.col_tariff'), field: 'base_price', align: 'left' },
  {
    name: 'customer',
    label: t('logistics.col_customer'),
    field: 'last_leg_delivery_type',
    align: 'left',
  },
  { name: 'actions', label: '', field: 'id', align: 'right', required: true },
]);
const routeView = useColumnChooser('logistics-routes', routeColumns);
/** The whole row opens the route (or the delivery mode it carries). */
const onRouteClick = useRowOpen<ShippingRoute>((row) => openRouteEdit(row));

async function load() {
  loading.value = true;
  error.value = null;
  try {
    [places.value, routes.value] = await Promise.all([listPlaces(), listRoutes()]);
  } catch (err) {
    error.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    loading.value = false;
  }
}

// --- Place create / edit ---
const placeDialog = ref(false);
const placeEditId = ref<string | null>(null);
const placeForm = reactive({
  name: '',
  type: 'warehouse',
  code: '',
  city: '',
  country: null as string | null,
  address_line1: '',
  address_line2: '',
  postal_code: '',
  parent_id: null as string | null,
  is_warehouse: true,
  customs_clearance: false,
  // Blank = not set (nothing billed, the start-up list flags it); 0 = none, on purpose.
  customs_declaration_fee: '',
  customs_regime: null as string | null,
  dropship_enabled: false,
});
const placePostalCodes = ref<string[]>([]);
// Unsaved edits are not lost on Escape, backdrop or navigation (R9 / T5).
const placeSnapshot = useFormSnapshot(() => ({ placeForm, codes: placePostalCodes.value }));
const placeGuard = useDialogGuard({
  isOpen: () => placeDialog.value,
  close: () => (placeDialog.value = false),
  isDirty: placeSnapshot.isDirty,
});
const placeKind = computed<'zone' | 'node'>(() => (isGeoType(placeForm.type) ? 'zone' : 'node'));

/** The fee as sent: only on a clearance place; blank stays "not set", 0 is kept. */
function declarationFee(): string | null {
  if (isGeoType(placeForm.type) || !placeForm.customs_clearance) return null;
  const raw = String(placeForm.customs_declaration_fee ?? '').trim();
  return raw === '' ? null : raw;
}

function resetPlaceForm() {
  placeForm.name = '';
  placeForm.type = 'warehouse';
  placeForm.code = '';
  placeForm.city = '';
  placeForm.country = null;
  placeForm.address_line1 = '';
  placeForm.address_line2 = '';
  placeForm.postal_code = '';
  placeForm.parent_id = null;
  placeForm.is_warehouse = true;
  placeForm.customs_clearance = false;
  placeForm.customs_declaration_fee = '';
  placeForm.customs_regime = null;
  placeForm.dropship_enabled = false;
  placePostalCodes.value = [];
}

function openPlaceCreate(kind: 'zone' | 'node') {
  dialogError.value = null;
  placeEditId.value = null;
  resetPlaceForm();
  if (kind === 'zone') {
    // Une commune, le plus souvent ; pays repris de la zone racine.
    placeForm.type = 'municipality';
    placeForm.is_warehouse = false;
    placeForm.country = zoneRows.value.find((z) => !z.parent_id)?.country ?? null;
  }
  placeSnapshot.take();
  placeDialog.value = true;
}

function openPlaceEdit(p: Place) {
  dialogError.value = null;
  placeEditId.value = p.id;
  placeForm.name = p.name;
  placeForm.type = p.type;
  placeForm.code = p.code ?? '';
  placeForm.city = p.city ?? '';
  placeForm.country = p.country;
  placeForm.address_line1 = p.address_line1 ?? '';
  placeForm.address_line2 = p.address_line2 ?? '';
  placeForm.postal_code = p.postal_code ?? '';
  placeForm.parent_id = p.parent_id;
  placeForm.is_warehouse = p.is_warehouse;
  placeForm.customs_clearance = p.customs_clearance;
  placeForm.customs_declaration_fee = p.customs_declaration_fee ?? '';
  placeForm.customs_regime = p.customs_regime;
  placeForm.dropship_enabled = p.dropship_enabled;
  placePostalCodes.value = [];
  if (isGeoType(p.type)) {
    getPlacePostalCodes(p.id)
      .then((codes) => {
        // Loaded after opening: part of the initial state unless already edited.
        const clean = !placeSnapshot.isDirty();
        placePostalCodes.value = codes;
        if (clean) placeSnapshot.take();
      })
      .catch(() => {
        // Non bloquant : l'édition des autres champs reste possible.
      });
  }
  placeSnapshot.take();
  placeDialog.value = true;
}

async function submitPlace() {
  const country = (placeForm.country ?? '').trim().toUpperCase();
  const codes = placePostalCodes.value.map((c) => c.trim()).filter((c) => c.length > 0);
  if (isGeoType(placeForm.type) && codes.length > 0 && !country) {
    dialogError.value = t('logistics.country_required');
    return;
  }
  saving.value = true;
  dialogError.value = null;
  const payload = {
    name: placeForm.name.trim(),
    type: placeForm.type,
    code: placeForm.code.trim() || null,
    city: placeForm.city.trim() || null,
    country: country || null,
    // Une zone géographique n'a pas d'adresse postale (ses codes postaux
    // servent à la déduction de zone, pas à l'affichage).
    address_line1: isGeoType(placeForm.type) ? null : placeForm.address_line1.trim() || null,
    address_line2: isGeoType(placeForm.type) ? null : placeForm.address_line2.trim() || null,
    postal_code: isGeoType(placeForm.type) ? null : placeForm.postal_code.trim() || null,
    parent_id: placeForm.parent_id,
    is_warehouse: placeForm.is_warehouse,
    customs_clearance: placeForm.customs_clearance,
    customs_declaration_fee: declarationFee(),
    customs_regime: isGeoType(placeForm.type) ? null : placeForm.customs_regime,
    dropship_enabled: isGeoType(placeForm.type) ? false : placeForm.dropship_enabled,
  };
  try {
    let saved: Place;
    if (placeEditId.value) {
      saved = await updatePlace(placeEditId.value, payload);
    } else {
      saved = await createPlace(payload);
    }
    if (isGeoType(placeForm.type) && country) {
      await setPlacePostalCodes(saved.id, country, codes);
    }
    placeDialog.value = false;
    notice.value = t('logistics.place_saved');
    await load();
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    saving.value = false;
  }
}

// --- Route create / edit (tronçons logistiques) ---
const routeDialog = ref(false);
const routeEditId = ref<string | null>(null);
const routeForm = reactive<{
  name: string;
  from_place_id: string | null;
  to_place_id: string | null;
  mode: string;
  service_level: string | null;
  customer_label: string;
  eta_days: number | null;
  price_per_kg: string;
  base_price: string;
  import_fixed_basis_kg: string;
  free_shipping_threshold: string;
  is_to_customer: boolean;
  billing_basis: BillingBasis;
  /** kg counted per m³; empty = the transport's convention. */
  dim_factor: string;
}>({
  name: '',
  from_place_id: null,
  to_place_id: null,
  mode: 'sea',
  service_level: null,
  customer_label: '',
  eta_days: null,
  price_per_kg: '',
  base_price: '',
  import_fixed_basis_kg: '',
  free_shipping_threshold: '',
  is_to_customer: false,
  billing_basis: 'volumetric_max',
  dim_factor: '',
});
/** The metadata of the route being edited, kept whole (other keys survive). */
const routeMetadata = ref<Record<string, unknown>>({});

/** kg counted per m³ when the route does not say: the trade's conventions. */
const defaultDimFactor = computed(() => (routeForm.mode === 'air' ? 167 : 1000));
const effectiveDimFactor = computed(() => {
  const own = Number(routeForm.dim_factor);
  return own > 0 ? own : defaultDimFactor.value;
});
const billingBasisOptions = computed(() => [
  { value: 'volumetric_max', label: t('logistics.billing_volumetric') },
  { value: 'actual_weight', label: t('logistics.billing_actual') },
]);
/** What the admin typed per m³, kept while it still gives the price per kg
 * (the kg price is rounded to the cent: re-deriving the m³ price from it
 * would rewrite the field under their fingers). */
const perM3Draft = ref<string | null>(null);
function perKgFromM3(perM3: number): string {
  return String(Math.round((perM3 / effectiveDimFactor.value) * 100) / 100);
}
/** The tariff per m³: price per kg × kg counted per m³, and back. */
const pricePerM3 = computed<string>({
  get: () => {
    const draft = perM3Draft.value;
    if (draft !== null && draft !== '' && perKgFromM3(Number(draft)) === routeForm.price_per_kg) {
      return draft;
    }
    const perKg = Number(routeForm.price_per_kg);
    if (routeForm.price_per_kg === '' || !Number.isFinite(perKg)) return '';
    return String(Math.round(perKg * effectiveDimFactor.value));
  },
  set: (value) => {
    const text = value == null ? '' : String(value);
    perM3Draft.value = text;
    const perM3 = Number(text);
    routeForm.price_per_kg = text === '' || !Number.isFinite(perM3) ? '' : perKgFromM3(perM3);
  },
});
/** An import route: the price of an imported article bills its freight,
 * the only computation that counts the volume. */
const isImportRouteForm = computed(() => !!routeForm.service_level && !routeForm.is_to_customer);
/** One parcel worked through: what the chosen basis bills (price per kg
 * plus the spread fixed fee, as the article price does). */
const billingExample = computed<string | null>(() => {
  const perKg = Number(routeForm.price_per_kg || 0);
  const fixed = Number(routeForm.base_price || 0);
  const basis = Number(routeForm.import_fixed_basis_kg || 0);
  const rate = perKg + (fixed > 0 && basis > 0 ? fixed / basis : 0);
  if (!(rate > 0)) return null;
  const weight = 5;
  const volume = 0.06;
  const billed =
    routeForm.billing_basis === 'actual_weight'
      ? weight
      : Math.max(weight, Math.round(volume * effectiveDimFactor.value * 100) / 100);
  const example = t('logistics.billing_example', {
    kg: billed,
    price: Math.round(billed * rate * 100) / 100,
    currency: shopConfig.currency,
  });
  // The price per kg is kept to the cent: say what a typed m³ tariff became.
  const draft = perM3Draft.value;
  if (routeForm.billing_basis === 'volumetric_max' && draft !== null && draft !== '') {
    const stored = Math.round(perKg * effectiveDimFactor.value * 100) / 100;
    if (stored !== Number(draft)) {
      return `${example} ${t('logistics.per_m3_rounded', {
        per_kg: routeForm.price_per_kg,
        per_m3: stored,
        currency: shopConfig.currency,
      })}`;
    }
  }
  return example;
});

/** What a billable kg of the import route costs once the fixed fee is spread. */
const importRatePreview = computed<{ text: string; warn: boolean } | null>(() => {
  const fixed = Number(routeForm.base_price || 0);
  if (!(fixed > 0)) return null;
  const basis = Number(routeForm.import_fixed_basis_kg || 0);
  if (!(basis > 0)) return { text: t('logistics.fixed_not_billed'), warn: true };
  const share = fixed / basis;
  const rate = Number(routeForm.price_per_kg || 0) + share;
  return {
    text: t('logistics.fixed_spread', {
      share: Math.round(share * 100) / 100,
      rate: Math.round(rate * 100) / 100,
      currency: shopConfig.currency,
    }),
    warn: false,
  };
});
const routeBands = ref<BandRow[]>([]);
// Unsaved edits are not lost on Escape, backdrop or navigation (R9 / T5).
const routeSnapshot = useFormSnapshot(() => ({ routeForm, bands: routeBands.value }));
const routeGuard = useDialogGuard({
  isOpen: () => routeDialog.value,
  close: () => (routeDialog.value = false),
  isDirty: routeSnapshot.isDirty,
});

function routeTransportSummary(r: ShippingRoute): string {
  return [
    modeLabel(r.mode),
    r.service_level ? serviceLevelLabel(r.service_level) : null,
    r.eta_days != null ? t('delivery_modes.days', { n: r.eta_days }) : null,
  ]
    .filter((v): v is string => !!v)
    .join(' · ');
}

// Forfait + prix au kg + grille ; rien de tarifé = gratuit.
function routePriceSummary(r: ShippingRoute): string {
  const parts: string[] = [];
  if (Number(r.base_price ?? 0) > 0) parts.push(r.base_price ?? '');
  if (Number(r.price_per_kg ?? 0) > 0) {
    parts.push(
      r.route_metadata?.billing_basis === 'actual_weight'
        ? `${r.price_per_kg}/kg (${t('logistics.billed_actual')})`
        : `${r.price_per_kg}/kg`,
    );
  }
  const n = r.weight_bands?.length ?? 0;
  if (n > 0) parts.push(t('delivery_modes.bands', { n }, n));
  return parts.length > 0 ? parts.join(' + ') : t('delivery_modes.free');
}

function resetRouteForm() {
  routeForm.name = '';
  routeForm.from_place_id = null;
  routeForm.to_place_id = null;
  routeForm.mode = 'sea';
  routeForm.service_level = null;
  routeForm.customer_label = '';
  routeForm.eta_days = null;
  routeForm.price_per_kg = '';
  routeForm.base_price = '';
  routeForm.import_fixed_basis_kg = '';
  routeForm.free_shipping_threshold = '';
  routeForm.is_to_customer = false;
  routeForm.billing_basis = 'volumetric_max';
  routeForm.dim_factor = '';
  routeMetadata.value = {};
  perM3Draft.value = null;
  routeBands.value = [];
}

function openRouteCreate() {
  dialogError.value = null;
  routeEditId.value = null;
  resetRouteForm();
  routeSnapshot.take();
  routeDialog.value = true;
}

function openRouteEdit(r: ShippingRoute) {
  // Un mode de livraison client a son propre formulaire, simplifié.
  if (r.is_to_customer && r.last_leg_delivery_type) {
    openDeliveryEdit(r);
    return;
  }
  dialogError.value = null;
  routeEditId.value = r.id;
  routeForm.name = r.name;
  routeForm.from_place_id = r.from_place_id;
  routeForm.to_place_id = r.to_place_id;
  routeForm.mode = r.mode;
  routeForm.service_level = r.service_level;
  routeForm.customer_label = r.customer_label ?? '';
  routeForm.eta_days = r.eta_days;
  routeForm.price_per_kg = r.price_per_kg ?? '';
  routeForm.base_price = r.base_price ?? '';
  routeForm.import_fixed_basis_kg = r.import_fixed_basis_kg ?? '';
  routeForm.free_shipping_threshold = r.free_shipping_threshold ?? '';
  routeForm.is_to_customer = r.is_to_customer;
  routeMetadata.value = { ...(r.route_metadata ?? {}) };
  perM3Draft.value = null;
  routeForm.billing_basis =
    routeMetadata.value.billing_basis === 'actual_weight' ? 'actual_weight' : 'volumetric_max';
  const factor = routeMetadata.value.dim_factor_kg_per_m3;
  routeForm.dim_factor =
    typeof factor === 'number' || typeof factor === 'string' ? String(factor) : '';
  routeBands.value = bandRows(r.weight_bands);
  routeSnapshot.take();
  routeDialog.value = true;
}

/** The route's metadata with the billing keys set (the other keys kept). */
function routeMetadataPayload(): Record<string, unknown> {
  const meta: Record<string, unknown> = { ...routeMetadata.value };
  if (!isImportRouteForm.value) return meta;
  // Read by the last-leg tariff only; the API refuses them on an import route.
  for (const key of [
    'min_total',
    'max_total',
    'value_rate',
    'price_per_value_rate',
    'value_percent',
    'price_per_value_percent',
    'weight_unit',
  ]) {
    delete meta[key];
  }
  meta.billing_basis = routeForm.billing_basis;
  const factor = String(routeForm.dim_factor ?? '').trim();
  if (routeForm.billing_basis === 'volumetric_max' && factor) {
    meta.dim_factor_kg_per_m3 = factor;
  } else if (routeForm.billing_basis === 'volumetric_max') {
    delete meta.dim_factor_kg_per_m3;
  }
  return meta;
}

async function submitRoute() {
  if (!routeForm.from_place_id || !routeForm.to_place_id) {
    dialogError.value = t('logistics.ends_required');
    return;
  }
  if (routeForm.from_place_id === routeForm.to_place_id) {
    dialogError.value = t('logistics.ends_differ');
    return;
  }
  saving.value = true;
  dialogError.value = null;
  const payload = {
    name: routeForm.name.trim(),
    from_place_id: routeForm.from_place_id,
    to_place_id: routeForm.to_place_id,
    mode: routeForm.mode,
    service_level: (!routeForm.is_to_customer && routeForm.service_level) || null,
    customer_label: routeForm.customer_label.trim() || null,
    // v-model.number leaves an empty field as "" at runtime — coerce to null.
    eta_days:
      typeof routeForm.eta_days === 'number' && !Number.isNaN(routeForm.eta_days)
        ? routeForm.eta_days
        : null,
    price_per_kg: routeForm.price_per_kg.trim() || null,
    base_price: routeForm.base_price.trim() || null,
    import_fixed_basis_kg:
      routeForm.service_level && !routeForm.is_to_customer
        ? String(routeForm.import_fixed_basis_kg ?? '').trim() || null
        : null,
    weight_bands: isImportRouteForm.value ? null : bandsPayload(routeBands.value),
    // q-input clearable sets null; keep the payload a string or null.
    free_shipping_threshold: isImportRouteForm.value
      ? null
      : (routeForm.free_shipping_threshold ?? '').trim() || null,
    is_to_customer: routeForm.is_to_customer,
    route_metadata: routeMetadataPayload(),
    last_leg_delivery_type: null,
    always_available: false,
  };
  try {
    if (routeEditId.value) {
      await updateRoute(routeEditId.value, payload);
    } else {
      await createRoute(payload);
    }
    routeDialog.value = false;
    notice.value = t('logistics.route_saved');
    await load();
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
  } finally {
    saving.value = false;
  }
}

// --- Modes de livraison client (dialogue partagé avec « Modes de livraison ») ---
const deliveryDialog = ref(false);
const deliveryEditing = ref<ShippingRoute | null>(null);
function openDeliveryCreate() {
  deliveryEditing.value = null;
  deliveryDialog.value = true;
}
function openDeliveryEdit(r: ShippingRoute) {
  deliveryEditing.value = r;
  deliveryDialog.value = true;
}
async function onDeliverySaved() {
  notice.value = t('logistics.route_saved');
  await load();
}

onMounted(load);
</script>

<style scoped lang="scss">
// q-table ne coupe pas les cellules : les noms et trajets longs passent à
// la ligne plutôt que d'élargir le tableau.
.cell-wrap {
  white-space: normal;
  min-width: 140px;
}

.place-roles {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
</style>
