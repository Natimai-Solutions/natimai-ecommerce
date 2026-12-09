<template>
  <div>
    <div class="row items-center q-mb-xs">
      <h3 class="admin-subtitle col q-mb-none">{{ $t('variants.title') }}</h3>
      <q-btn flat dense no-caps icon="ph:plus" :label="$t('variants.add')" @click="openCreate" />
    </div>
    <p class="admin-hint q-mb-sm">
      {{ $t('variants.intro') }}
    </p>

    <AppNotice v-if="error" tone="error" dense class="q-mb-sm">{{ error }}</AppNotice>

    <AppNotice
      v-if="drifted.length"
      tone="warning"
      dense
      class="q-mb-sm"
      data-testid="variants-drifted"
    >
      <div>{{ $t('variants.drifted', { n: drifted.length }) }}</div>
      <q-btn
        flat
        dense
        no-caps
        color="primary"
        class="q-mt-xs"
        :label="$t('variants.realign')"
        :loading="realigning"
        data-testid="variants-realign"
        @click="onRealign"
      />
    </AppNotice>

    <q-markup-table v-if="variants.length" dense flat bordered class="q-mb-sm">
      <thead>
        <tr>
          <th v-for="axis in axes" :key="axis" class="text-left">{{ axis }}</th>
          <th class="text-left">{{ $t('variants.h_reference') }}</th>
          <th class="text-right">{{ $t('variants.h_price') }}</th>
          <th class="text-right">{{ $t('variants.h_extra') }}</th>
          <th class="text-right">{{ $t('variants.h_stock') }}</th>
          <th class="text-center">{{ $t('variants.h_active') }}</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="v in variants" :key="v.id" :class="{ 'text-subtle': !v.is_active }">
          <td v-for="axis in axes" :key="axis">{{ v.variant_options?.[axis] ?? '—' }}</td>
          <td class="font-mono">{{ v.supplier_sku || v.vendor_part_number || '—' }}</td>
          <td class="text-right">
            <span class="font-mono">{{ money(v.sale_price_cached ?? v.base_price) }}</span>
            <span
              v-if="v.pricing_mode !== parentMode"
              class="text-caption text-muted block"
              data-testid="variant-own-mode"
            >
              {{ $t('variants.own_mode', { mode: modeLabel(v.pricing_mode) }) }}
            </span>
          </td>
          <td class="text-right font-mono text-muted">
            {{ v.price_extra != null ? `+ ${money(v.price_extra)}` : '—' }}
          </td>
          <td class="text-right">
            <span class="font-mono">{{ qty(v.available_quantity) }}</span>
            <span class="text-caption text-muted">
              {{
                $t('variants.stock_split', {
                  local: qty(v.local_quantity),
                  supplier: qty(v.supplier_quantity),
                })
              }}
            </span>
          </td>
          <td class="text-center">
            <StatusTag
              v-if="v.is_active"
              :label="$t('variants.active')"
              tone="ok"
              icon="ph:check-circle"
            />
            <StatusTag
              v-else
              :label="$t('variants.inactive')"
              tone="neutral"
              icon="ph:minus-circle"
            />
          </td>
          <td class="text-right no-wrap">
            <q-btn
              :aria-label="$t('common.edit')"
              flat
              dense
              round
              icon="ph:pencil-simple"
              size="sm"
              @click="openEdit(v)"
            >
              <q-tooltip>{{ $t('common.edit') }}</q-tooltip>
            </q-btn>
            <q-btn
              :aria-label="$t('variants.remove')"
              v-if="v.is_active"
              flat
              dense
              round
              icon="ph:trash"
              size="sm"
              color="negative"
              :loading="busyId === v.id"
              @click="onDeactivate(v)"
            >
              <q-tooltip>{{ $t('variants.remove') }}</q-tooltip>
            </q-btn>
            <q-btn
              v-else
              :aria-label="$t('variants.reactivate')"
              flat
              dense
              round
              icon="ph:arrow-counter-clockwise"
              size="sm"
              :loading="busyId === v.id"
              data-testid="variant-reactivate"
              @click="onReactivate(v)"
            >
              <q-tooltip>{{ $t('variants.reactivate') }}</q-tooltip>
            </q-btn>
            <q-btn
              v-if="!v.is_active"
              :aria-label="$t('variants.delete_forever')"
              flat
              dense
              round
              icon="ph:trash"
              size="sm"
              color="negative"
              :loading="busyId === v.id"
              data-testid="variant-delete-forever"
              @click="onDeleteForever(v)"
            >
              <q-tooltip>{{ $t('variants.delete_forever') }}</q-tooltip>
            </q-btn>
          </td>
        </tr>
      </tbody>
    </q-markup-table>
    <div v-else-if="!loading" class="text-caption text-subtle q-mb-sm">
      {{ $t('variants.none') }}
    </div>

    <q-dialog v-model="dialog">
      <q-card class="app-dialog">
        <q-card-section class="app-dialog__head">
          <h2 class="app-dialog__title">
            {{ editing ? $t('variants.edit_title') : $t('variants.new_title') }}
          </h2>
        </q-card-section>
        <q-form @submit.prevent="submit">
          <q-card-section class="q-gutter-sm">
            <AppNotice v-if="dialogError" tone="error" dense>{{ dialogError }}</AppNotice>

            <div class="text-caption text-muted">{{ $t('variants.options') }}</div>
            <div v-for="(row, i) in optionRows" :key="i" class="row q-col-gutter-xs items-center">
              <q-select
                :model-value="row.name || null"
                :options="optionNames(i)"
                :label="$t('variants.option')"
                use-input
                input-debounce="0"
                outlined
                dense
                class="col-5"
                :data-testid="`variant-option-${i}`"
                @filter="
                  (needle: string, update: (fn: () => void) => void) =>
                    update(() => (nameFilter[i] = needle))
                "
                @new-value="(text: string, done: NewValueDone) => addOption(text, done)"
                @update:model-value="(name: string | null) => setOptionName(row, name)"
              >
                <template #no-option>
                  <q-item dense>
                    <q-item-section class="text-muted">{{
                      $t('variants.option_add_hint')
                    }}</q-item-section>
                  </q-item>
                </template>
              </q-select>
              <q-select
                :model-value="row.value || null"
                :options="optionValues(row, i)"
                :label="$t('variants.value')"
                :disable="!row.name"
                use-input
                input-debounce="0"
                emit-value
                map-options
                outlined
                dense
                class="col-5"
                :data-testid="`variant-value-${i}`"
                @filter="
                  (needle: string, update: (fn: () => void) => void) =>
                    update(() => (valueFilter[i] = needle))
                "
                @new-value="(text: string, done: NewValueDone) => addValue(row, text, done)"
                @update:model-value="(value: string | null) => (row.value = value ?? '')"
              >
                <template #option="scope">
                  <q-item v-bind="scope.itemProps">
                    <q-item-section v-if="scope.opt.swatch" avatar>
                      <span class="variant-swatch" :style="{ background: scope.opt.swatch }" />
                    </q-item-section>
                    <q-item-section>{{ scope.opt.label }}</q-item-section>
                  </q-item>
                </template>
                <template #no-option>
                  <q-item dense>
                    <q-item-section class="text-muted">{{
                      $t('variants.value_add_hint')
                    }}</q-item-section>
                  </q-item>
                </template>
              </q-select>
              <q-btn
                :aria-label="$t('variants.remove_option')"
                flat
                dense
                round
                icon="ph:x"
                class="col-1"
                @click="optionRows.splice(i, 1)"
              >
                <q-tooltip>{{ $t('variants.remove_option') }}</q-tooltip>
              </q-btn>
            </div>
            <q-btn
              flat
              dense
              no-caps
              icon="ph:plus"
              :label="$t('variants.add_option')"
              @click="optionRows.push({ name: '', value: '' })"
            />
            <router-link to="/variant-options" class="text-caption q-ml-sm" target="_blank">{{
              $t('variants.referential_link')
            }}</router-link>

            <q-input v-model="form.name" :label="$t('variants.display_name')" outlined dense />
            <div class="row q-col-gutter-sm">
              <q-input
                v-model="form.supplier_sku"
                :label="$t('variants.reference')"
                outlined
                dense
                class="col-6"
              />
              <q-input
                v-model="form.ean"
                :label="$t('variants.ean')"
                outlined
                dense
                class="col-6"
              />
            </div>
            <q-select
              v-model="form.pricing_mode"
              :options="pricingModes"
              :label="$t('variants.pricing_mode')"
              :hint="
                followsParentMode
                  ? $t('variants.pricing_mode_follows')
                  : $t('variants.pricing_mode_own', { mode: modeLabel(parentMode) })
              "
              emit-value
              map-options
              outlined
              dense
              data-testid="variant-pricing-mode"
            />
            <q-input
              v-if="showExtra"
              v-model="form.price_extra"
              :label="$t('variants.extra')"
              :hint="$t('variants.extra_hint', { price: money(parentPrice) })"
              type="number"
              step="1"
              outlined
              dense
              clearable
              data-testid="variant-price-extra"
            />
            <div class="row q-col-gutter-sm">
              <q-input
                :model-value="hasExtra ? derivedPrice : form.base_price"
                :label="computedPrice ? $t('variants.price_computed') : $t('variants.price')"
                :hint="
                  computedPrice
                    ? $t('variants.price_computed_hint')
                    : hasExtra
                      ? $t('variants.price_derived')
                      : undefined
                "
                :readonly="hasExtra || computedPrice"
                data-testid="variant-price"
                type="number"
                step="1"
                min="0"
                outlined
                dense
                class="col-6"
                @update:model-value="(value) => (form.base_price = String(value ?? ''))"
              />
              <q-input
                v-model="form.cost_amount"
                :label="computedPrice ? $t('variants.cost_required') : $t('variants.cost')"
                :hint="computedPrice ? $t('variants.cost_computed_hint') : $t('variants.cost_hint')"
                data-testid="variant-cost"
                type="number"
                step="1"
                min="0"
                outlined
                dense
                class="col-6"
              />
            </div>
            <div class="row q-col-gutter-sm">
              <q-input
                v-model="form.supplier_quantity"
                :label="$t('variants.supplier_stock')"
                type="number"
                step="1"
                min="0"
                outlined
                dense
                class="col-6"
              />
              <q-input
                v-model="form.local_quantity"
                :label="$t('variants.local_stock')"
                :hint="$t('variants.local_hint')"
                type="number"
                step="1"
                min="0"
                outlined
                dense
                class="col-6"
              />
            </div>
            <div class="row q-col-gutter-sm">
              <!-- The variant's own image: from the media library, dropped
                   here, or a pasted URL. -->
              <ImageDropTarget
                class="col-8"
                kind="product"
                :label="$t('variants.image')"
                @uploaded="onImageDropped"
              >
                <q-input
                  v-model="form.image_url"
                  :label="$t('variants.image')"
                  :hint="$t('variants.image_hint')"
                  outlined
                  dense
                  clearable
                  data-testid="variant-image"
                >
                  <template v-if="form.image_url" #prepend>
                    <img :src="form.image_url" alt="" class="variant-image__thumb" />
                  </template>
                  <template #append>
                    <q-btn
                      flat
                      dense
                      no-caps
                      icon="ph:images"
                      :label="$t('variants.media')"
                      data-testid="variant-image-library"
                      @click="mediaPickerOpen = true"
                    />
                  </template>
                </q-input>
              </ImageDropTarget>
              <q-input
                v-model.number="form.weight"
                :label="$t('variants.weight')"
                type="number"
                step="0.001"
                outlined
                dense
                class="col-4"
              />
            </div>

            <!-- Ce que la variante change (ex. processeur : i7) : des lignes
                 product_specs à elle, qui font trouver la fiche parente. -->
            <template v-if="specsOn && specRows.length">
              <div class="text-caption text-muted q-mt-sm">{{ $t('variants.specs') }}</div>
              <p class="admin-hint q-mb-xs">{{ $t('variants.specs_hint') }}</p>
              <div class="row q-col-gutter-sm" data-testid="variant-specs">
                <div v-for="row in specRows" :key="row.key" class="col-6">
                  <q-input
                    v-if="row.type === 'numeric'"
                    v-model="specValues[row.key]"
                    :label="row.label"
                    :suffix="row.unit ?? undefined"
                    :hint="specHint(row)"
                    inputmode="decimal"
                    outlined
                    dense
                    clearable
                  />
                  <q-select
                    v-else
                    :model-value="specValues[row.key] || null"
                    :options="specOptions(row)"
                    :label="row.label"
                    :hint="specHint(row)"
                    use-input
                    fill-input
                    hide-selected
                    input-debounce="0"
                    new-value-mode="add-unique"
                    outlined
                    dense
                    clearable
                    @filter="
                      (needle: string, update: (fn: () => void) => void) =>
                        update(() => (specFilter[row.key] = needle))
                    "
                    @input-value="(value: string) => (specValues[row.key] = value)"
                    @update:model-value="
                      (value: string | null) => (specValues[row.key] = value ?? '')
                    "
                  />
                </div>
              </div>
            </template>
          </q-card-section>
          <q-card-actions align="right" class="app-dialog__actions">
            <q-btn
              v-if="editing"
              flat
              no-caps
              :label="$t('variants.full_form')"
              data-testid="variant-full-form"
              @click="onFullForm"
            />
            <q-space />
            <q-btn flat no-caps :label="$t('common.cancel')" v-close-popup />
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :label="editing ? $t('variants.save') : $t('variants.create')"
              :loading="saving"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>
    <MediaPicker v-model="mediaPickerOpen" kind="product" @select="onPickImage" />
  </div>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { intlLocale } from '@app/utils';
import { computed, onMounted, reactive, ref, watch } from 'vue';
import AppNotice from '@app/ui/AppNotice.vue';
import StatusTag from '@app/ui/StatusTag.vue';
import {
  createVariant,
  deactivateVariant,
  deleteVariantPermanently,
  listVariants,
  reactivateVariant,
  realignVariants,
  updateVariant,
} from '@/api/variants';
import { adjustInventory } from '@/api/inventory';
import { getSpecForm, setProductSpecs, type SpecFormRow } from '@/api/productSpecs';
import { apiErrorCode, extractApiError } from '@/api/errors';
import {
  createVariantOption,
  createVariantOptionValue,
  listVariantOptions,
  type VariantOption,
} from '@/api/variantOptions';
import { useConfirm } from '@/composables/useConfirm';
import ImageDropTarget from '@/components/ImageDropTarget.vue';
import MediaPicker from '@/components/MediaPicker.vue';
import type { MediaAsset } from '@/api/media';
import type { ProductPublic } from '@/stores/products';
import { useShopConfigStore } from '@/stores/shopConfig';

const { t } = useI18n();
const { confirmDelete } = useConfirm();

const props = defineProps<{
  productId: string;
  /** The parent's fixed price (null: computed pricing, no supplement possible). */
  parentPrice?: string | null;
  /**
   * The parent's price is computed (cost, margin, tax — local or import
   * mode): so is each variant's, a price typed here would be ignored.
   */
  priceComputed?: boolean;
  /**
   * The article as stored: its variants follow its pricing mode, cost
   * currency, tax rate and category; the ones that do not are reported.
   */
  parent?: ProductPublic | null;
  /** The variant whose form opens once the list is loaded (opened from the products list). */
  openVariantId?: string | null;
}>();
const emit = defineEmits<{ changed: []; fullForm: [variant: ProductPublic] }>();

const shopConfig = useShopConfigStore();
const variants = ref<ProductPublic[]>([]);
const axes = ref<string[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);
const busyId = ref<string | null>(null);

function money(value: unknown): string {
  const n = Number(value);
  return Number.isFinite(n) ? `${n.toLocaleString(intlLocale())} ${shopConfig.currency}` : '—';
}
function qty(value: unknown): string {
  const n = Number(value);
  return Number.isFinite(n) ? String(Math.round(n)) : '0';
}

const mediaPickerOpen = ref(false);

function onPickImage(asset: MediaAsset) {
  form.image_url = asset.url;
}

/** An image dropped on the field, uploaded without opening the library. */
function onImageDropped(assets: MediaAsset[]) {
  const asset = assets[assets.length - 1];
  if (asset) form.image_url = asset.url;
}

/**
 * What a variant takes from its article and cannot be set in its form: a
 * difference there is drift, reported. The pricing mode is not in the list:
 * the form sets it per variant, and the table shows it when it differs.
 */
const FOLLOWED = ['cost_currency', 'tax_rate_id', 'category_id'] as const;

/** The variants that no longer match the article they belong to. */
const drifted = computed(() => {
  const parent = props.parent as Record<string, unknown> | null | undefined;
  if (!parent) return [];
  return variants.value.filter((v) => {
    const rec = v as unknown as Record<string, unknown>;
    return FOLLOWED.some((field) => (rec[field] ?? null) !== (parent[field] ?? null));
  });
});

const realigning = ref(false);

async function onRealign() {
  realigning.value = true;
  error.value = null;
  try {
    const res = await realignVariants(props.productId);
    variants.value = res.variants;
    axes.value = res.axes;
    emit('changed');
  } catch (err) {
    error.value = extractApiError(err) ?? t('variants.realign_failed');
  } finally {
    realigning.value = false;
  }
}

async function load() {
  loading.value = true;
  error.value = null;
  try {
    const [res] = await Promise.all([listVariants(props.productId), loadReferential()]);
    variants.value = res.variants;
    axes.value = res.axes;
    openRequested();
  } catch (err) {
    error.value = extractApiError(err) ?? t('variants.load_failed');
  } finally {
    loading.value = false;
  }
}

// --- dialog ------------------------------------------------------------
const dialog = ref(false);
const saving = ref(false);
const dialogError = ref<string | null>(null);
const editing = ref<ProductPublic | null>(null);

/**
 * The price is computed from the cost: by the variant's own pricing mode
 * once it exists, by the article's for a new one.
 */
const computedPrice = computed(() => form.pricing_mode !== 'fixed');

type PricingMode = ProductPublic['pricing_mode'];
const MODE_KEYS: Record<PricingMode, string> = {
  import: 'product_form.pm_import',
  domestic: 'product_form.pm_domestic',
  fixed: 'product_form.pm_fixed',
};
function modeLabel(mode: PricingMode): string {
  return t(MODE_KEYS[mode]);
}
/** The article's stored pricing mode: what a variant takes unless given its own. */
const parentMode = computed<PricingMode>(
  () => props.parent?.pricing_mode ?? (props.priceComputed ? 'domestic' : 'fixed'),
);
const pricingModes = computed(() =>
  (Object.keys(MODE_KEYS) as PricingMode[])
    .filter((mode) => mode !== 'import' || !shopConfig.isSimple || form.pricing_mode === 'import')
    .map((mode) => ({ value: mode, label: modeLabel(mode) })),
);
const followsParentMode = computed(() => form.pricing_mode === parentMode.value);

/** Every field of the variant, for the rare ones this form does not carry. */
function onFullForm() {
  if (!editing.value) return;
  const variant = editing.value;
  dialog.value = false;
  emit('fullForm', variant);
}
const optionRows = ref<{ name: string; value: string }[]>([]);

// --- the options referential ----------------------------------------------
// Options and values are picked from the referential (« Couleur = Noir »),
// in its spelling; one typed that it lacks is added to it with Enter.
type NewValueDone = (item?: unknown, mode?: 'add' | 'add-unique' | 'toggle') => void;
const referential = ref<VariantOption[]>([]);
const nameFilter = reactive<Record<number, string>>({});
const valueFilter = reactive<Record<number, string>>({});

function matches(text: string, needle: string | undefined): boolean {
  return !needle || text.toLocaleLowerCase().includes(needle.toLocaleLowerCase());
}

function referentialOption(name: string): VariantOption | undefined {
  const folded = name.trim().toLocaleLowerCase();
  return referential.value.find((o) => o.name.toLocaleLowerCase() === folded);
}

/** The option names a row can take: not one another row already has. */
function optionNames(index: number): string[] {
  const taken = new Set(
    optionRows.value.filter((_, i) => i !== index).map((r) => r.name.toLocaleLowerCase()),
  );
  return referential.value
    .map((o) => o.name)
    .filter((name) => !taken.has(name.toLocaleLowerCase()) && matches(name, nameFilter[index]));
}

function optionValues(row: { name: string }, index: number) {
  const option = referentialOption(row.name);
  return (option?.values ?? [])
    .filter((v) => matches(v.value, valueFilter[index]))
    .map((v) => ({
      label: v.value,
      value: v.value,
      swatch: option?.is_color ? (v.swatch ?? null) : null,
    }));
}

function setOptionName(row: { name: string; value: string }, name: string | null) {
  row.name = name ?? '';
  const option = referentialOption(row.name);
  if (!option?.values.some((v) => v.value === row.value)) row.value = '';
}

async function loadReferential() {
  try {
    referential.value = await listVariantOptions();
  } catch {
    // The form still opens; the save reports what the server refuses.
  }
}

async function addOption(text: string, done: NewValueDone) {
  const name = text.trim();
  const known = referentialOption(name);
  if (known) return done(known.name, 'add-unique');
  if (!name) return done();
  try {
    const option = await createVariantOption({ name });
    referential.value = [...referential.value, option];
    done(option.name, 'add-unique');
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
    done();
  }
}

async function addValue(row: { name: string; value: string }, text: string, done: NewValueDone) {
  const option = referentialOption(row.name);
  const value = text.trim();
  if (!option || !value) return done();
  const known = option.values.find(
    (v) => v.value.toLocaleLowerCase() === value.toLocaleLowerCase(),
  );
  if (known) {
    row.value = known.value;
    return done();
  }
  try {
    const updated = await createVariantOptionValue(option.id, { value });
    referential.value = referential.value.map((o) => (o.id === updated.id ? updated : o));
    const added = updated.values.find(
      (v) => v.value.toLocaleLowerCase() === value.toLocaleLowerCase(),
    );
    row.value = added?.value ?? value;
    done();
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
    done();
  }
}
const form = reactive({
  pricing_mode: 'fixed',
  name: '',
  supplier_sku: '',
  ean: '',
  base_price: '',
  /** Null once cleared with the field's (x). */
  price_extra: '',
  cost_amount: '',
  supplier_quantity: '0',
  local_quantity: '0',
  image_url: '',
  weight: null as number | null,
});
/** The variant this dialog created, if any (a retry then updates it). */
let createdId: string | null = null;
let originalLocal = '0';

/**
 * Switched from a computed price to a fixed one: the last computed price is
 * proposed, rather than the figure stored while the price was computed
 * (ignored then, and often the article's price) or 0. Declared after
 * `form`: a watch reads its source as soon as it is created.
 */
watch(
  () => form.pricing_mode,
  (mode, previous) => {
    const variant = editing.value;
    if (mode !== 'fixed' || !variant || variant.pricing_mode === 'fixed') return;
    if (previous === undefined || previous === mode) return;
    // Once: a price typed since (or this prefill) is kept on a later switch.
    if (form.base_price !== str(variant.base_price)) return;
    const last = Number(variant.sale_price_cached);
    if (last > 0) form.base_price = String(last);
  },
);

// --- characteristics the variant changes ---------------------------------
// One row per spec definition of the parent's category; the parent's value
// is the hint, the variant's own value (product_specs, source « manual ») is
// what the search and the storefront filters read for the parent.
const specsOn = computed(() => shopConfig.moduleOn('specs'));
const specRows = ref<SpecFormRow[]>([]);
const specValues = reactive<Record<string, string>>({});
const specFilter = reactive<Record<string, string>>({});
const parentSpecValues = reactive<Record<string, string>>({});
let specOriginal: Record<string, string> = {};

function specValueOf(row: SpecFormRow): string {
  if (row.value_numeric != null) return String(Number(row.value_numeric));
  return row.value_text ?? '';
}

function specOptions(row: SpecFormRow): string[] {
  const needle = (specFilter[row.key] ?? '').toLowerCase();
  return row.suggestions.filter((s) => !needle || s.toLowerCase().includes(needle));
}

function specHint(row: SpecFormRow): string {
  const inherited = parentSpecValues[row.key];
  return inherited ? t('variants.spec_parent', { value: inherited }) : t('variants.spec_empty');
}

function resetSpecs() {
  specRows.value = [];
  for (const key of Object.keys(specValues)) delete specValues[key];
  for (const key of Object.keys(parentSpecValues)) delete parentSpecValues[key];
  specOriginal = {};
}

async function loadSpecs(variant: ProductPublic | null) {
  resetSpecs();
  if (!specsOn.value) return;
  try {
    const parent = await getSpecForm({ productId: props.productId });
    for (const row of parent.specs) parentSpecValues[row.key] = specValueOf(row);
    const own = variant ? await getSpecForm({ productId: variant.id }) : parent;
    specRows.value = own.specs;
    for (const row of own.specs) {
      const value = variant ? specValueOf(row) : '';
      specOriginal[row.key] = value;
      specValues[row.key] = value;
    }
  } catch {
    resetSpecs();
  }
}

async function saveSpecs(variantId: string) {
  if (!specsOn.value) return;
  const changed = specRows.value
    .filter((row) => (specValues[row.key] ?? '') !== (specOriginal[row.key] ?? ''))
    .map((row) => ({ key: row.key, value: (specValues[row.key] ?? '').trim() || null }));
  if (changed.length === 0) return;
  await setProductSpecs(variantId, changed);
}

/** Supplement typed (R9 / T6): the price is parent + supplement, read-only. */
/**
 * A supplement over the article's price only means something between two
 * fixed prices: a computed price (the variant's or the article's) ignores it.
 */
const showExtra = computed(() => props.parentPrice != null && !computedPrice.value);
const hasExtra = computed(() => showExtra.value && (form.price_extra ?? '').trim() !== '');
const derivedPrice = computed(() => {
  const base = Number(props.parentPrice ?? 0);
  const extra = Number(form.price_extra);
  return String(
    Math.max(0, (Number.isFinite(base) ? base : 0) + (Number.isFinite(extra) ? extra : 0)),
  );
});

function str(v: unknown): string {
  if (v == null) return '';
  return typeof v === 'number' ? String(v) : typeof v === 'string' ? v : '';
}

function openCreate() {
  editing.value = null;
  createdId = null;
  dialogError.value = null;
  optionRows.value = axes.value.length
    ? axes.value.map((name) => ({ name, value: '' }))
    : [{ name: referential.value[0]?.name ?? '', value: '' }];
  Object.assign(form, {
    name: '',
    supplier_sku: '',
    ean: '',
    base_price: '',
    pricing_mode: parentMode.value,
    price_extra: '',
    cost_amount: '',
    supplier_quantity: '0',
    local_quantity: '0',
    image_url: '',
    weight: null,
  });
  originalLocal = '0';
  dialog.value = true;
  void loadSpecs(null);
}

function openEdit(variant: ProductPublic) {
  editing.value = variant;
  createdId = null;
  dialogError.value = null;
  optionRows.value = Object.entries(variant.variant_options ?? {}).map(([name, value]) => ({
    name,
    value,
  }));
  const rec = variant as unknown as Record<string, unknown>;
  Object.assign(form, {
    pricing_mode: variant.pricing_mode,
    name: str(rec.name),
    supplier_sku: str(rec.supplier_sku),
    ean: str(rec.ean),
    base_price: str(rec.base_price),
    price_extra: rec.price_extra == null ? '' : String(Number(rec.price_extra)),
    cost_amount: str(rec.cost_amount),
    supplier_quantity: qty(rec.supplier_quantity),
    local_quantity: qty(rec.local_quantity),
    image_url: str(rec.image_url),
    weight: rec.weight == null ? null : Number(rec.weight),
  });
  originalLocal = form.local_quantity;
  dialog.value = true;
  void loadSpecs(variant);
}

function optionsPayload(): Record<string, string> {
  const out: Record<string, string> = {};
  for (const row of optionRows.value) {
    const name = row.name.trim();
    const value = row.value.trim();
    if (name && value) out[name] = value;
  }
  return out;
}

async function saveLocalStock(variantId: string, initial: boolean) {
  const next = qty(form.local_quantity);
  if (next === originalLocal) return;
  await adjustInventory({
    product_id: variantId,
    place_id: null,
    quantity: next,
    reason: initial ? t('variants.reason_initial') : t('variants.reason_edit'),
  });
}

async function submit() {
  saving.value = true;
  dialogError.value = null;
  const options = optionsPayload();
  if (!Object.keys(options).length) {
    dialogError.value = t('variants.err_option');
    saving.value = false;
    return;
  }
  // The variant's first stock: on creation, and on a retry after it.
  const initial = !editing.value || editing.value.id === createdId;
  try {
    let saved: ProductPublic;
    if (editing.value) {
      saved = await updateVariant(editing.value.id, {
        variant_options: options,
        ...(form.pricing_mode !== editing.value.pricing_mode
          ? { pricing_mode: form.pricing_mode }
          : {}),
        name: form.name.trim() || undefined,
        supplier_sku: form.supplier_sku.trim() || null,
        ean: form.ean.trim() || null,
        base_price: form.base_price.trim() || '0.00',
        // Supplement field hidden: kept while the price is computed (it comes
        // back with a fixed article), cleared under a typed price — the API
        // would otherwise replace that price with article + supplement.
        price_extra: showExtra.value
          ? (form.price_extra ?? '').trim() || null
          : computedPrice.value
            ? undefined
            : null,
        cost_amount: form.cost_amount.trim() || '0.00',
        supplier_quantity: form.supplier_quantity.trim() || '0',
        image_url: form.image_url.trim() || null,
        weight: form.weight,
      });
    } else {
      saved = await createVariant(props.productId, {
        options,
        name: form.name.trim() || null,
        supplier_sku: form.supplier_sku.trim() || null,
        ean: form.ean.trim() || null,
        base_price: form.base_price.trim() || null,
        price_extra: hasExtra.value ? (form.price_extra ?? '').trim() : null,
        cost_amount: form.cost_amount.trim() || null,
        supplier_quantity: form.supplier_quantity.trim() || null,
        image_url: form.image_url.trim() || null,
        weight: form.weight,
      });
      // From here on the variant exists: a retry after a failure below
      // updates it rather than creating it again (duplicate options), with
      // what it took from the article (blank cost, price, image or weight)
      // rather than blanks that would now mean 0 or none.
      createdId = saved.id;
      editing.value = saved;
      const rec = saved as unknown as Record<string, unknown>;
      Object.assign(form, {
        base_price: str(rec.base_price),
        price_extra: rec.price_extra == null ? '' : String(Number(rec.price_extra)),
        cost_amount: str(rec.cost_amount),
        image_url: str(rec.image_url),
        weight: rec.weight == null ? null : Number(rec.weight),
      });
      // A new variant takes the article's pricing mode: its own is set after.
      if (form.pricing_mode !== saved.pricing_mode) {
        saved = await updateVariant(saved.id, { pricing_mode: form.pricing_mode });
      }
    }
    await saveLocalStock(saved.id, initial);
    originalLocal = qty(form.local_quantity);
    await saveSpecs(saved.id);
    dialog.value = false;
    await load();
    emit('changed');
  } catch (err) {
    dialogError.value = extractApiError(err) ?? t('common.save_failed');
    // Created before the failure: listed already.
    if (createdId) await load();
  } finally {
    saving.value = false;
  }
}

async function onReactivate(variant: ProductPublic) {
  busyId.value = variant.id;
  error.value = null;
  try {
    await reactivateVariant(props.productId, variant.id);
    await load();
    emit('changed');
  } catch (err) {
    error.value = extractApiError(err) ?? t('variants.reactivate_failed');
  } finally {
    busyId.value = null;
  }
}

/** Why the server kept a variant (`details.reasons` of the refusal). */
function blockedReasons(err: unknown): string[] {
  const details = (err as { response?: { data?: { error?: { details?: unknown } } } }).response
    ?.data?.error?.details;
  const reasons = (details as { reasons?: unknown } | undefined)?.reasons;
  return Array.isArray(reasons) ? reasons.filter((r): r is string => typeof r === 'string') : [];
}

async function onDeleteForever(variant: ProductPublic) {
  if (!(await confirmDelete(variant.name, t('variants.delete_forever_warning')))) return;
  busyId.value = variant.id;
  error.value = null;
  try {
    await deleteVariantPermanently(props.productId, variant.id);
    await load();
    emit('changed');
  } catch (err) {
    const reasons = blockedReasons(err);
    error.value =
      apiErrorCode(err) === 'product.variant.delete.blocked' && reasons.length
        ? t('variants.delete_blocked', {
            reasons: reasons.map((r) => t(`variants.delete_reason.${r}`)).join(', '),
          })
        : (extractApiError(err) ?? t('common.delete_failed'));
  } finally {
    busyId.value = null;
  }
}

async function onDeactivate(variant: ProductPublic) {
  if (!(await confirmDelete(variant.name, t('variants.remove')))) return;
  busyId.value = variant.id;
  error.value = null;
  try {
    await deactivateVariant(props.productId, variant.id);
    await load();
    emit('changed');
  } catch (err) {
    error.value = extractApiError(err) ?? t('variants.remove_failed');
  } finally {
    busyId.value = null;
  }
}

watch(
  () => props.productId,
  () => void load(),
);
/** Open the form of the variant the list was asked for, once. */
let openedFor: string | null = null;
function openRequested() {
  const id = props.openVariantId;
  if (!id || id === openedFor) return;
  const variant = variants.value.find((v) => v.id === id);
  if (!variant) return;
  openedFor = id;
  openEdit(variant);
}
watch(
  () => props.openVariantId,
  (id) => {
    if (!id) openedFor = null;
    else openRequested();
  },
);
onMounted(() => {
  void shopConfig.load();
  void load();
});
</script>

<style scoped lang="scss">
.variant-swatch {
  display: inline-block;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  border: 1px solid var(--n-line-2);
}
.variant-image__thumb {
  width: 32px;
  height: 32px;
  object-fit: cover;
  border-radius: var(--n-radius-sm);
}
</style>
