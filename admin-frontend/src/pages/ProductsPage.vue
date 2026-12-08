<template>
  <q-page class="admin-page">
    <PageHeader :title="$t('products.title')" :hint="$t('products.hint')">
      <template #actions>
        <q-btn
          flat
          no-caps
          icon="ph:arrow-clockwise"
          :label="$t('common.refresh')"
          :loading="store.loading"
          @click="store.fetchPage()"
        />
        <q-btn
          color="primary"
          unelevated
          no-caps
          icon="ph:plus"
          :label="$t('products.new')"
          @click="openCreate"
        />
      </template>
    </PageHeader>

    <div class="admin-toolbar">
      <q-input
        v-model="searchInput"
        :label="$t('products.search')"
        outlined
        dense
        clearable
        debounce="300"
        class="products__search"
        @update:model-value="onSearchChange"
      >
        <template #prepend>
          <q-icon name="ph:magnifying-glass" />
        </template>
      </q-input>
      <q-select
        v-model="activeFilter"
        :options="filterOptions"
        :label="$t('common.status')"
        outlined
        dense
        emit-value
        map-options
        style="min-width: 260px"
        @update:model-value="onFilterChange"
      />
      <q-select
        v-model="sort"
        :options="sortOptions"
        :label="$t('products.sort')"
        outlined
        dense
        emit-value
        map-options
        style="min-width: 220px"
        data-testid="products-sort"
        @update:model-value="onSortChange"
      />
      <q-select
        v-model="saleModeFilter"
        :options="saleModeOptions"
        :label="$t('products.f_sale_mode')"
        outlined
        dense
        emit-value
        map-options
        style="min-width: 180px"
        data-testid="products-sale-mode"
        @update:model-value="onSaleModeChange"
      />
      <q-select
        v-model="contentFilters"
        :options="contentOptions"
        :label="$t('products.f_content')"
        outlined
        dense
        multiple
        emit-value
        map-options
        use-chips
        clearable
        style="min-width: 220px"
        data-testid="products-content"
        @update:model-value="onContentChange"
      />
      <q-btn
        v-if="aiOn && !selected.length"
        flat
        no-caps
        icon="ph:sparkle"
        :label="$t('products.ai_batch')"
        data-testid="products-ai-batch"
        @click="openAiBatch(false)"
      >
        <q-tooltip>{{ $t('products.ai_batch_filters_hint') }}</q-tooltip>
      </q-btn>
      <q-space />
      <ColumnChooser
        :options="columnView.options.value"
        :hidden="columnView.hidden.value"
        @toggle="columnView.setHidden"
        @reset="columnView.reset"
      />
    </div>

    <div v-if="store.error || notice" class="admin-notices">
      <AppNotice v-if="store.error" tone="error" dense>{{ store.error }}</AppNotice>
      <AppNotice v-if="notice" tone="success" dense>{{ notice }}</AppNotice>
    </div>

    <div v-if="selected.length" class="admin-toolbar">
      <span class="text-body2">{{ $t('products.n_selected', { n: selected.length }) }}</span>
      <q-btn
        v-if="selectedDrafts.length"
        color="primary"
        unelevated
        no-caps
        icon="ph:upload-simple"
        :label="$t('products.publish_n', { n: selectedDrafts.length })"
        :loading="publishing"
        data-testid="publish-selected"
        @click="publish(selectedDrafts.map((p) => p.id))"
      />
      <q-btn
        :unelevated="!selectedDrafts.length"
        :outline="!!selectedDrafts.length"
        color="primary"
        no-caps
        icon="ph:eye"
        :label="$t('products.publish_as_is')"
        :loading="publishing"
        @click="publishSelected(true)"
      >
        <q-tooltip>
          {{ $t('products.publish_as_is_hint') }}
        </q-tooltip>
      </q-btn>
      <q-btn
        flat
        no-caps
        icon="ph:eye-slash"
        :label="$t('products.back_pending')"
        :loading="publishing"
        @click="publishSelected(false)"
      />
      <q-btn
        flat
        no-caps
        icon="ph:file-text"
        :label="$t('products.to_quote')"
        :loading="publishing"
        data-testid="products-to-quote"
        @click="setSaleMode('quote')"
      >
        <q-tooltip>{{ $t('products.to_quote_hint') }}</q-tooltip>
      </q-btn>
      <q-btn
        flat
        no-caps
        icon="ph:shopping-bag"
        :label="$t('products.to_direct')"
        :loading="publishing"
        @click="setSaleMode('direct')"
      />
      <q-btn
        v-if="aiOn"
        flat
        no-caps
        icon="ph:sparkle"
        :label="$t('products.ai_batch_n', { n: selected.length })"
        data-testid="products-ai-batch-selected"
        @click="openAiBatch(true)"
      />
    </div>

    <q-table
      v-model:selected="selected"
      :rows="store.items"
      :columns="columns"
      :visible-columns="columnView.visibleColumns.value"
      row-key="id"
      selection="multiple"
      :loading="store.loading"
      flat
      bordered
      hide-pagination
      :rows-per-page-options="[0]"
      dense
      @row-click="onRowClick"
    >
      <template #body-cell-image="props">
        <q-td :props="props">
          <button
            type="button"
            class="product-thumb__btn"
            :aria-label="`${$t('products.image_zoom')} — ${props.row.name}`"
          >
            <q-img
              :src="props.row.image_url || props.row.supplier_image_url || placeholderImg"
              :ratio="1"
              width="48px"
              no-spinner
              fit="contain"
              class="product-thumb"
            >
              <template #error>
                <div class="absolute-full flex flex-center product-thumb__fallback">
                  <q-icon name="ph:image-broken" class="text-subtle" />
                </div>
              </template>
            </q-img>
            <q-menu anchor="center right" self="center left">
              <q-img
                :src="props.row.image_url || props.row.supplier_image_url || placeholderImg"
                :ratio="1"
                width="280px"
                fit="contain"
                :alt="props.row.name"
              />
            </q-menu>
          </button>
        </q-td>
      </template>

      <template #body-cell-name="props">
        <q-td :props="props">
          <div class="text-body2 row items-center no-wrap">
            <StatusTag
              v-if="props.row.is_draft"
              :label="$t('products.draft')"
              tone="warn"
              icon="ph:pencil-simple"
              class="q-mr-xs"
              data-testid="product-draft-badge"
            />
            <StatusTag
              v-if="aiPendingIds.has(props.row.id)"
              :label="$t('ai.pending_badge')"
              tone="warn"
              icon="ph:sparkle"
              class="q-mr-xs"
              data-testid="product-ai-badge"
            />
            <RowLink :title="props.row.name" data-testid="product-open" @open="openEdit(props.row)">
              {{ props.row.name }}
            </RowLink>
          </div>
          <div class="text-caption text-muted">
            <q-chip
              v-if="props.row.has_variants"
              dense
              size="sm"
              icon="ph:stack"
              :label="$t('products.n_variants', { n: props.row.variants_count ?? 0 })"
            />
            <q-chip
              v-else-if="props.row.parent_product_id"
              dense
              size="sm"
              :label="variantLabel(props.row)"
            />
            {{ props.row.manufacturer || '—' }}
            <q-icon
              v-if="props.row.overridden_fields?.length"
              name="ph:lock"
              size="xs"
              class="q-ml-xs text-warning"
            >
              <q-tooltip>
                {{ $t('products.locked', { n: props.row.overridden_fields.length }) }}
              </q-tooltip>
            </q-icon>
          </div>
        </q-td>
      </template>

      <template #body-cell-origin="props">
        <q-td :props="props">
          <q-select
            :aria-label="`${$t('products.col_origin')} — ${props.row.name}`"
            :model-value="props.row.supplier_place_id ?? null"
            :options="placeOptions"
            dense
            outlined
            options-dense
            emit-value
            map-options
            clearable
            hide-bottom-space
            placeholder="—"
            style="min-width: 200px"
            :disable="store.savingOriginIds.has(props.row.id)"
            :loading="store.savingOriginIds.has(props.row.id)"
            @update:model-value="(val) => onOriginChange(props.row, val)"
          />
        </q-td>
      </template>

      <template #body-cell-price="props">
        <q-td :props="props" class="font-mono text-right">
          {{ money(props.row.sale_price_cached) }}
        </q-td>
      </template>

      <template #body-cell-cost="props">
        <q-td :props="props" class="font-mono text-right">
          {{ money(props.row.unit_cost_cached) }}
        </q-td>
      </template>

      <template #body-cell-margin="props">
        <q-td :props="props" class="text-right" data-testid="product-margin">
          <template v-if="props.row.margin_cached != null">
            <div
              class="font-mono"
              :class="{ 'text-negative': Number(props.row.margin_cached) < 0 }"
            >
              {{ money(props.row.margin_cached) }}
            </div>
            <div class="text-caption text-subtle">{{ pct(props.row.margin_pct_cached) }}</div>
          </template>
          <span v-else class="text-subtle">
            —
            <q-tooltip>{{ $t('products.unknown_cost') }}</q-tooltip>
          </span>
        </q-td>
      </template>

      <template #body-cell-storefront="props">
        <q-td :props="props" align="center">
          <span v-if="isVisible(props.row)">
            <StatusTag
              :label="
                props.row.published_without_enrichment
                  ? $t('products.published_as_is')
                  : $t('products.visible')
              "
              :tone="props.row.published_without_enrichment ? 'warn' : 'ok'"
              icon="ph:eye"
            />
            <q-tooltip v-if="props.row.published_without_enrichment">
              {{ $t('products.shown_as_is') }}
            </q-tooltip>
          </span>
          <span v-else data-testid="product-storefront-hidden">
            <StatusTag :label="$t('products.hidden')" tone="neutral" icon="ph:eye-slash" />
            <div
              v-for="reason in hiddenReasons(props.row)"
              :key="reason"
              class="text-caption text-subtle"
            >
              {{ reason }}
            </div>
            <q-tooltip v-if="!props.row.storefront_blockers">
              {{ $t('products.pending_hint') }}
            </q-tooltip>
          </span>
        </q-td>
      </template>

      <template #body-cell-active="props">
        <q-td :props="props" align="center">
          <q-toggle
            :model-value="props.row.is_admin_active"
            color="positive"
            :disable="store.togglingIds.has(props.row.id)"
            @update:model-value="store.toggleActive(props.row)"
          />
        </q-td>
      </template>

      <template #body-cell-actions="props">
        <q-td :props="props" class="table-actions-cell">
          <RowActionsMenu :loading="publishingIds.has(props.row.id)">
            <RowAction
              icon="ph:pencil-simple"
              :label="$t('common.edit')"
              @click="openEdit(props.row)"
            />
            <RowAction
              v-if="props.row.is_draft"
              icon="ph:upload-simple"
              :label="$t('products.publish')"
              :disable="publishing"
              data-testid="product-publish"
              @click="publish([props.row.id])"
            />
            <RowAction
              v-if="!props.row.parent_product_id"
              icon="ph:stack"
              :label="$t('products.variants_menu')"
              data-testid="product-variants"
              @click="openEdit(props.row, 'variants')"
            />
            <RowAction
              icon="ph:clock-counter-clockwise"
              :label="$t('products.price_log')"
              data-testid="product-price-history"
              @click="openHistory(props.row)"
            />
            <RowAction
              v-if="!props.row.parent_product_id"
              icon="ph:copy"
              :label="$t('products.duplicate_tip')"
              data-testid="product-duplicate"
              @click="openDuplicate(props.row)"
            />
          </RowActionsMenu>
        </q-td>
      </template>

      <template #no-data>
        <div class="full-width text-center text-subtle q-pa-md">{{ $t('products.none') }}</div>
      </template>
    </q-table>

    <!-- Journal des prix -->
    <q-dialog v-model="historyOpen">
      <q-card class="app-dialog app-dialog--wide">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">
            {{ $t('products.price_log_of', { name: historyProduct?.name }) }}
          </h2>
          <p class="app-dialog__text">
            {{ $t('products.price_log_hint') }}
          </p>
        </q-card-section>
        <q-card-section>
          <AppNotice v-if="historyError" tone="error" dense>{{ historyError }}</AppNotice>
          <div v-else-if="historyLoading" class="text-center q-pa-md">
            <q-spinner size="2em" />
          </div>
          <div v-else-if="!history.length" class="text-subtle q-pa-md text-center">
            {{ $t('products.no_change') }}
          </div>
          <q-markup-table v-else dense flat bordered>
            <thead>
              <tr>
                <th class="text-left">{{ $t('products.h_date') }}</th>
                <th class="text-right">{{ $t('products.h_old') }}</th>
                <th class="text-right">{{ $t('products.h_new') }}</th>
                <th class="text-left">{{ $t('products.h_cause') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="e in history" :key="e.id">
                <td>{{ formatDateTime(e.created_at) }}</td>
                <td class="text-right font-mono">{{ e.old_price ?? '—' }}</td>
                <td class="text-right font-mono">{{ e.new_price ?? '—' }}</td>
                <td>{{ reasonLabel(e.reason) }}</td>
              </tr>
            </tbody>
          </q-markup-table>
        </q-card-section>
        <q-card-actions align="right" class="app-dialog__actions">
          <q-btn flat no-caps :label="$t('common.close')" v-close-popup />
        </q-card-actions>
      </q-card>
    </q-dialog>

    <ProductFormDialog
      v-model="formOpen"
      :product="editingProduct"
      :duplicate-of="duplicateSource"
      :focus-section="focusSection"
      :open-variant-id="openVariantId"
      @full-form="openVariantFull"
      @saved="store.fetchPage()"
    />

    <AiBatchDialog
      v-if="aiOn"
      v-model="aiBatchOpen"
      :initial="aiBatchInitial"
      @sent="onAiBatchSent"
    />

    <div class="row justify-end q-mt-md">
      <q-pagination
        v-model="currentPage"
        :max="totalPages"
        :max-pages="6"
        boundary-numbers
        @update:model-value="store.setPage($event)"
      />
    </div>
  </q-page>
</template>

<script setup lang="ts">
import { storefrontBlockerLabel } from '@/utils/storefrontBlockers';
import { extractApiError } from '@/api/errors';
import { useI18n } from 'vue-i18n';
import { labels } from '@/i18n/global';
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useQuasar } from 'quasar';
import type { QTableColumn } from 'quasar';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import PageHeader from '@/components/PageHeader.vue';
import { formatMoney, intlLocale } from '@app/utils';
import { useShopConfigStore } from '@/stores/shopConfig';
import {
  useProductsStore,
  type ActiveFilter,
  type PriceHistoryEntry,
  type ProductSort,
  type ProductPublic,
  type SaleModeFilter,
  type ContentFilter,
} from '@/stores/products';
import { pendingAiEntities, type AiBatchSelection } from '@/api/ai';
import AiBatchDialog from '@/components/AiBatchDialog.vue';
import { listPlaces, type Place } from '@/api/logistics';
import ProductFormDialog from '@/components/ProductFormDialog.vue';
import ColumnChooser from '@/components/table/ColumnChooser.vue';
import RowAction from '@/components/table/RowAction.vue';
import RowActionsMenu from '@/components/table/RowActionsMenu.vue';
import RowLink from '@/components/table/RowLink.vue';
import { useColumnChooser, useRowOpen } from '@/composables/useTableView';

const { t } = useI18n();

const store = useProductsStore();
const shopConfig = useShopConfigStore();

const formOpen = ref(false);
const editingProduct = ref<ProductPublic | null>(null);
/** Article dont « Dupliquer » pré-remplit le formulaire de création. */
const duplicateSource = ref<ProductPublic | null>(null);
/** Form section brought into view on opening (« … » › Variants). */
const focusSection = ref<string | null>(null);
/** The variant whose form opens on top of its article's. */
const openVariantId = ref<string | null>(null);

function openCreate() {
  openRequest++;
  editingProduct.value = null;
  duplicateSource.value = null;
  focusSection.value = null;
  openVariantId.value = null;
  formOpen.value = true;
}
function openForm(product: ProductPublic, section: string | null, variantId: string | null) {
  editingProduct.value = product;
  duplicateSource.value = null;
  focusSection.value = section;
  openVariantId.value = variantId;
  formOpen.value = true;
}
/**
 * A variant is edited from its article: one form for a variant, wherever it
 * is opened from. The article's form opens on its variants, that variant's
 * form on top.
 */
/**
 * The last row asked for: a variant's article arriving after another row was
 * opened is dropped, instead of swapping the product under an open form.
 */
let openRequest = 0;
function openEdit(product: ProductPublic, section: string | null = null) {
  const request = ++openRequest;
  const parentId = product.parent_product_id;
  if (!parentId) {
    openForm(product, section, null);
    return;
  }
  const stillWanted = () => request === openRequest && !formOpen.value;
  store.fetchOne(parentId).then(
    (parent) => {
      if (stillWanted()) openForm(parent, 'variants', product.id);
    },
    // The article cannot be read: the variant's own form is better than nothing.
    () => {
      if (stillWanted()) openForm(product, section, null);
    },
  );
}
/** Every field of a variant, asked from its form in the article. */
function openVariantFull(variant: ProductPublic) {
  formOpen.value = false;
  void nextTick(() => openForm(variant, null, null));
}
/** The whole row opens the form; checkbox, image, fields and menu keep their action. */
const onRowClick = useRowOpen<ProductPublic>((row) => openEdit(row));
/** Nouveau produit pré-rempli depuis `product` ; l'original n'est pas touché. */
function openDuplicate(product: ProductPublic) {
  openRequest++;
  editingProduct.value = null;
  focusSection.value = null;
  openVariantId.value = null;
  duplicateSource.value = product;
  formOpen.value = true;
}
const searchInput = ref(store.search);
const activeFilter = ref<ActiveFilter>(store.activeFilter);
const currentPage = ref(store.page);

const places = ref<Place[]>([]);
const placeOptions = computed(() =>
  places.value.map((p) => ({ label: p.code ? `${p.name} (${p.code})` : p.name, value: p.id })),
);

function onOriginChange(product: Parameters<typeof store.updateOriginPlace>[0], value: unknown) {
  void store.updateOriginPlace(product, typeof value === 'string' ? value : null);
}

const placeholderImg =
  'data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48"/>';

const sort = ref<ProductSort>(store.sort);
const sortOptions = computed<{ label: string; value: ProductSort }[]>(() => [
  { label: t('products.s_recent'), value: '' },
  { label: t('products.s_margin_desc'), value: 'margin_desc' },
  { label: t('products.s_margin_asc'), value: 'margin_asc' },
  { label: t('products.s_rate_desc'), value: 'margin_pct_desc' },
  { label: t('products.s_rate_asc'), value: 'margin_pct_asc' },
  { label: t('products.s_price_desc'), value: 'price_desc' },
  { label: t('products.s_price_asc'), value: 'price_asc' },
  { label: t('products.s_cost_desc'), value: 'cost_desc' },
]);

function onSortChange(value: ProductSort) {
  store.applyFilters({ sort: value ?? '' });
  currentPage.value = 1;
}

const saleModeFilter = ref<SaleModeFilter>(store.saleModeFilter);
const saleModeOptions = computed<{ label: string; value: SaleModeFilter }[]>(() => [
  { label: t('products.fsm_all'), value: 'all' },
  { label: t('products.fsm_direct'), value: 'direct' },
  { label: t('products.fsm_quote'), value: 'quote' },
]);

function onSaleModeChange(value: SaleModeFilter) {
  store.applyFilters({ saleMode: value ?? 'all' });
  currentPage.value = 1;
}

// --- Content filters and AI batches (lot 3) ---
const aiOn = computed(() => shopConfig.moduleOn('ai_writing'));
const contentFilters = ref<ContentFilter[]>([...store.contentFilters]);
const contentOptions = computed<{ label: string; value: ContentFilter }[]>(() =>
  (['ai_draft', 'no_long_text', 'raw_title', 'no_icecat'] as const)
    .filter((value) => value !== 'ai_draft' || aiOn.value)
    .map((value) => ({ label: t(`products.fc_${value}`), value })),
);

function onContentChange(value: ContentFilter[] | null) {
  store.applyFilters({ content: value ?? [] });
  currentPage.value = 1;
}

/** Products of the page with an AI draft waiting (the « à relire » badge). */
const aiPendingIds = ref<Set<string>>(new Set());
watch(
  () => [aiOn.value, store.items.map((p) => p.id).join(',')],
  async () => {
    if (!aiOn.value || !store.items.length) {
      aiPendingIds.value = new Set();
      return;
    }
    try {
      aiPendingIds.value = await pendingAiEntities(store.items.map((p) => p.id));
    } catch {
      aiPendingIds.value = new Set(); // a missing badge is not worth an error
    }
  },
  { immediate: true },
);

const $q = useQuasar();
const router = useRouter();
const route = useRoute();
const aiBatchOpen = ref(false);
const aiBatchInitial = ref<Partial<AiBatchSelection>>({});

/** « Proposer en lot »: the ticked products, else the content filters shown. */
function openAiBatch(fromSelection: boolean) {
  aiBatchInitial.value = fromSelection
    ? { product_ids: selected.value.slice(0, 300).map((p) => p.id) }
    : { filters: [...contentFilters.value] };
  aiBatchOpen.value = true;
}

function onAiBatchSent() {
  selected.value = [];
  $q.notify({
    type: 'info',
    message: t('products.ai_batch_follow'),
    actions: [
      {
        label: t('products.ai_batch_open'),
        color: 'white',
        handler: () => void router.push({ path: '/ai', query: { tab: 'batches' } }),
      },
    ],
  });
}

/** `?edit=<id>` (from the AI review queue): open that product's form. */
async function openFromQuery() {
  const id = route.query.edit;
  if (typeof id !== 'string' || !id) return;
  try {
    openEdit(await store.fetchOne(id));
  } catch {
    // Gone or not readable: the list stays as it is.
  }
}

function money(value: string | null | undefined): string {
  return value == null ? '—' : formatMoney(value, shopConfig.currency);
}

function pct(value: string | null | undefined): string {
  return value == null
    ? '—'
    : `${Number(value).toLocaleString(intlLocale(), { maximumFractionDigits: 1 })} %`;
}

const filterOptions = [
  { label: t('products.f_all'), value: 'all' as const },
  { label: t('products.f_active'), value: 'active' as const },
  { label: t('products.f_enriched'), value: 'enriched' as const },
  { label: t('products.f_hidden'), value: 'hidden' as const },
  { label: t('products.f_inactive'), value: 'inactive' as const },
  { label: t('products.f_drafts'), value: 'draft' as const },
];

const selected = ref<ProductPublic[]>([]);

function variantLabel(product: ProductPublic): string {
  const options = Object.entries(product.variant_options ?? {}).map(([k, v]) => `${k} ${v}`);
  return options.length
    ? t('products.variant_of', { options: options.join(' / ') })
    : t('products.variant');
}
const publishing = ref(false);
/** The rows a « Publier » of their menu is running for. */
const publishingIds = ref(new Set<string>());
const notice = ref<string | null>(null);

/**
 * Listed on the storefront: the API names what hides it (`storefront_blockers`,
 * the storefront's own gates); without them, the content rule alone.
 */
function isVisible(product: ProductPublic): boolean {
  if (product.storefront_blockers) return product.storefront_blockers.length === 0;
  return (
    Boolean(product.is_enriched) ||
    !product.is_supplier_managed ||
    Boolean(product.published_without_enrichment)
  );
}

/** What hides the product, in words (empty when the API did not say). */
function hiddenReasons(product: ProductPublic): string[] {
  return (product.storefront_blockers ?? []).map((code) => storefrontBlockerLabel(t, code));
}

async function publishSelected(published: boolean) {
  if (!selected.value.length) return;
  publishing.value = true;
  notice.value = null;
  try {
    const updated = await store.publishProducts(
      selected.value.map((p) => p.id),
      published,
    );
    notice.value = published
      ? t('products.published_as_is_n', { n: updated })
      : t('products.back_to_enrichment', { n: updated });
    selected.value = [];
  } catch (err: unknown) {
    store.error = extractApiError(err) ?? t('products.publish_failed');
  } finally {
    publishing.value = false;
  }
}

async function setSaleMode(mode: 'direct' | 'quote') {
  if (!selected.value.length) return;
  publishing.value = true;
  notice.value = null;
  try {
    const updated = await store.setSaleMode(
      selected.value.map((p) => p.id),
      mode,
    );
    notice.value =
      mode === 'quote'
        ? t('products.to_quote_done', { n: updated })
        : t('products.to_direct_done', { n: updated });
    selected.value = [];
  } catch (err: unknown) {
    store.error = extractApiError(err) ?? t('common.save_failed');
  } finally {
    publishing.value = false;
  }
}

// --- Brouillons : publication unitaire ou en masse ------------------------
const selectedDrafts = computed(() => selected.value.filter((p) => p.is_draft));
// --- Journal des prix -------------------------------------------------------
const historyOpen = ref(false);
const historyProduct = ref<ProductPublic | null>(null);
const history = ref<PriceHistoryEntry[]>([]);
const historyLoading = ref(false);
const historyError = ref<string | null>(null);

const REASON_LABELS: Record<string, string> = labels({
  product_write: 'products.r_product',
  nightly: 'products.r_nightly',
  admin_inline: 'products.r_manual',
  scheduled: 'products.r_scheduled',
  refresh: 'products.r_refresh',
});

function reasonLabel(reason: string): string {
  const [kind, detail] = reason.split(':', 2);
  if (kind === 'currency_rate') return t('products.r_currency', { detail: detail ?? '' }).trim();
  if (kind === 'system_setting') return t('products.r_setting', { detail: detail ?? '' }).trim();
  if (kind?.startsWith('tax_rate')) return t('products.r_tax', { detail: detail ?? '' }).trim();
  if (kind?.startsWith('category'))
    return t('products.r_category', { kind: kind.replace('category_', '') });
  return REASON_LABELS[reason] ?? reason;
}

function formatDateTime(raw: string): string {
  const d = new Date(raw);
  return Number.isNaN(d.getTime()) ? raw : d.toLocaleString(intlLocale());
}

async function openHistory(product: ProductPublic) {
  historyProduct.value = product;
  historyOpen.value = true;
  historyLoading.value = true;
  historyError.value = null;
  history.value = [];
  try {
    history.value = await store.priceHistory(product.id);
  } catch (err: unknown) {
    historyError.value = extractApiError(err) ?? t('common.load_failed');
  } finally {
    historyLoading.value = false;
  }
}

async function publish(ids: string[]) {
  publishing.value = true;
  publishingIds.value = new Set(ids);
  notice.value = null;
  try {
    const res = await store.publishDrafts(ids);
    selected.value = [];
    notice.value = t('products.published_n', {
      n: res.published,
      already: res.already_published ? t('products.already_n', { n: res.already_published }) : '',
    });
  } catch (err: unknown) {
    store.error = extractApiError(err) ?? t('products.publish_failed');
  } finally {
    publishing.value = false;
    publishingIds.value = new Set();
  }
}

const columns = computed<QTableColumn[]>(() => [
  { name: 'image', label: '', field: 'image_url', align: 'left', required: true },
  {
    name: 'sku',
    label: t('products.col_sku'),
    field: (row) => row.supplier_sku || row.vendor_part_number || '—',
    align: 'left',
    classes: 'font-mono',
  },
  {
    name: 'name',
    label: t('products.col_name'),
    field: 'name',
    align: 'left',
    required: true,
    style: 'max-width: 480px',
  },
  {
    name: 'origin',
    label: t('products.col_origin'),
    field: 'supplier_place_id',
    align: 'left',
  },
  { name: 'price', label: t('products.col_price'), field: 'sale_price_cached', align: 'right' },
  { name: 'cost', label: t('products.col_cost'), field: 'unit_cost_cached', align: 'right' },
  { name: 'margin', label: t('products.col_margin'), field: 'margin_cached', align: 'right' },
  { name: 'storefront', label: t('products.col_shop'), field: 'is_enriched', align: 'center' },
  { name: 'active', label: t('products.col_active'), field: 'is_admin_active', align: 'center' },
  { name: 'actions', label: '', field: 'id', align: 'right', required: true },
]);

// The origin selector (200 px wide, also in the form) is hidden by default
// so the list fits a laptop screen; the chooser brings it back.
const columnView = useColumnChooser('products', columns, { hidden: ['origin'] });

const totalPages = computed(() => Math.max(1, Math.ceil(store.totalCount / store.pageSize)));

function onSearchChange(value: string | number | null) {
  store.applyFilters({ search: value == null ? '' : String(value) });
  currentPage.value = 1;
}

function onFilterChange(value: ActiveFilter) {
  store.applyFilters({ activeFilter: value });
  currentPage.value = 1;
}

onMounted(() => {
  void store.fetchPage();
  void loadPlaces();
  void openFromQuery();
});

async function loadPlaces() {
  try {
    places.value = await listPlaces();
  } catch {
    // Non-blocking: the origin selector simply stays empty if places fail to load.
  }
}
</script>

<style scoped lang="scss">
// Inline min-width forced a horizontal scroll on a phone (audit 2026-11).
.products__search {
  min-width: 320px;

  @media (max-width: 599px) {
    min-width: 0;
    width: 100%;
  }
}

.product-thumb {
  border-radius: 6px;
}

.product-thumb__btn {
  all: unset;
  display: block;
  cursor: zoom-in;
  border-radius: 6px;

  &:focus-visible {
    outline: 2px solid var(--n-accent);
    outline-offset: 2px;
  }
}

.product-thumb__fallback {
  background: var(--n-tile);
}
</style>
