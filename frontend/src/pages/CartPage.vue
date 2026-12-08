<template>
  <q-page class="cart page-container">
    <div class="cart__head">
      <h1 class="page-title">{{ $t('cart.title') }}</h1>
      <span v-if="cartStore.totalItems > 0" class="font-mono text-subtle">
        {{ $t('cart.count', { n: cartStore.totalItems }, cartStore.totalItems) }}
      </span>
    </div>

    <AppNotice v-if="cartStore.error" tone="error" class="cart__notice">
      {{ cartStore.error }}
      <template #action>
        <q-btn flat :label="$t('common.retry')" @click="loadCart" />
      </template>
    </AppNotice>

    <CartPriceNotice class="cart__notice" />

    <div v-if="cartStore.loading" class="cart__layout" aria-busy="true">
      <div class="cart__lines">
        <div v-for="n in 3" :key="n" class="cart-line">
          <q-skeleton square class="cart-line__skeleton" />
          <div class="cart-line__body">
            <q-skeleton type="text" width="55%" />
            <q-skeleton type="text" width="30%" />
          </div>
        </div>
      </div>
    </div>

    <div v-else-if="cartStore.items.length === 0" class="cart__empty">
      <q-icon name="ph:shopping-bag" size="44px" class="text-subtle" />
      <h2>{{ $t('cart.empty_title') }}</h2>
      <p>{{ $t('cart.empty_text') }}</p>
      <q-btn
        unelevated
        color="primary"
        :label="$t('cart.see_catalogue')"
        :to="{ name: 'catalogue' }"
      />
    </div>

    <div v-else class="cart__layout">
      <ul class="cart__lines">
        <li
          v-for="entry in cartStore.detailedItems"
          :key="entry.item.id"
          class="cart-line"
          :class="{ 'cart-line--unavailable': !!cartStore.unavailableCode(entry.item.product_id) }"
        >
          <router-link
            v-if="entry.product"
            :to="getProductRoute(entry.product)"
            class="cart-line__media"
            tabindex="-1"
            aria-hidden="true"
          >
            <ProductImage
              :src="entry.product.image_url ?? entry.product.supplier_image_url"
              :alt="entry.product.name"
              glyph-size="32px"
            />
          </router-link>
          <div v-else class="cart-line__media">
            <ProductImage :src="null" alt="" glyph-size="32px" />
          </div>

          <div class="cart-line__body">
            <span v-if="entry.product?.manufacturer" class="cart-line__brand">
              {{ entry.product.manufacturer }}
            </span>
            <router-link
              v-if="entry.product"
              :to="getProductRoute(entry.product)"
              class="cart-line__name"
            >
              {{ entry.product.name }}
            </router-link>
            <span v-else class="cart-line__name">
              {{ fallbackProductName(entry.item.product_id) }}
            </span>
            <span class="cart-line__meta font-mono">
              <template v-if="entry.product?.vendor_part_number">
                {{ entry.product.vendor_part_number }} ·
              </template>
              <template v-if="cartStore.unavailableCode(entry.item.product_id)">
                {{ $t('cart.line_on_quote') }}
              </template>
              <template v-else>
                {{ $t('cart.per_unit', { price: moneyLabel(entry.item.unit_price) }) }}
              </template>
            </span>
            <!-- Gone on quote since it was added: kept, not orderable (the
                 server says so on its cart; the quote request takes it). -->
            <p
              v-if="cartStore.unavailableCode(entry.item.product_id)"
              class="cart-line__unavailable"
              data-testid="cart-line-unavailable"
            >
              <q-icon name="ph:file-text" size="16px" />
              {{ $t('cart.line_quote_only') }}
            </p>

            <div class="cart-line__controls">
              <div
                class="qty"
                role="group"
                :aria-label="$t('cart.qty_of', { name: entry.product?.name ?? '' })"
              >
                <button
                  type="button"
                  class="qty__btn"
                  :aria-label="entry.item.quantity <= 1 ? $t('cart.remove') : $t('cart.qty_less')"
                  :disabled="cartStore.mutating"
                  @click="decreaseQuantity(entry.item.id, entry.item.quantity)"
                >
                  <q-icon :name="entry.item.quantity <= 1 ? 'ph:trash' : 'ph:minus'" size="16px" />
                </button>
                <span class="qty__value font-mono" aria-live="polite">
                  {{ entry.item.quantity }}
                </span>
                <button
                  type="button"
                  class="qty__btn"
                  :aria-label="$t('cart.qty_more')"
                  :disabled="cartStore.mutating"
                  @click="increaseQuantity(entry.item.id, entry.item.quantity)"
                >
                  <q-icon name="ph:plus" size="16px" />
                </button>
              </div>
              <button
                type="button"
                class="text-link"
                :disabled="cartStore.mutating"
                @click="removeItem(entry.item.id)"
              >
                {{ $t('cart.delete') }}
              </button>
            </div>
          </div>

          <span class="cart-line__total font-mono">{{
            cartStore.unavailableCode(entry.item.product_id)
              ? $t('cart.line_on_quote')
              : moneyLabel(entry.item.line_total)
          }}</span>
        </li>
      </ul>

      <aside class="cart__summary" :aria-label="$t('cart.summary')">
        <h2 class="cart__summary-title">{{ $t('cart.summary') }}</h2>
        <div class="cart__row">
          <span>{{ $t('cart.items') }}</span>
          <span class="font-mono">{{ cartStore.totalItems }}</span>
        </div>
        <div class="cart__row cart__row--total">
          <span>{{ $t('cart.subtotal') }}</span>
          <span class="font-mono">{{ moneyNumberLabel(cartStore.totalAmount) }}</span>
        </div>
        <div
          v-for="pack in packDiscounts"
          :key="pack.pack_id"
          class="cart__row cart__row--credit"
          data-testid="cart-pack-discount"
        >
          <span>{{
            $t('cart.pack_discount', { name: pack.name, n: pack.times }, pack.times)
          }}</span>
          <span class="font-mono">−{{ moneyNumberLabel(Number(pack.amount)) }}</span>
        </div>
        <!-- Imported articles are priced freight included, on one import
             mode: the customer chooses it here, for the whole cart. -->
        <q-select
          v-if="importModes.length > 1 && importedItems.length > 0"
          :model-value="currentImportMode"
          :options="importModeOptions"
          :label="$t('cart.import_mode')"
          :hint="
            currentImportMode === null
              ? $t('cart.import_mode_mixed')
              : importedFromLocalStock
                ? $t('cart.import_mode_local_hint')
                : $t('cart.import_mode_hint')
          "
          outlined
          dense
          emit-value
          map-options
          class="cart__import-mode"
          data-testid="cart-import-mode"
          :disable="cartStore.mutating"
          @update:model-value="changeImportMode"
        />
        <p class="cart__note">
          {{ $t('cart.note') }}
        </p>
        <ShippingEstimate />

        <p
          v-if="cartStore.hasUnavailable"
          class="cart__blocked"
          data-testid="cart-checkout-blocked"
        >
          {{ $t('cart.checkout_quote_only') }}
        </p>
        <q-btn
          unelevated
          data-testid="cart-checkout"
          color="primary"
          :label="$t('cart.checkout')"
          class="cart__checkout"
          :disable="cartStore.items.length === 0 || cartStore.mutating || cartStore.hasUnavailable"
          @click="goToCheckout"
        />
        <q-btn
          v-if="shopModules.isOn('quotes')"
          flat
          no-caps
          color="primary"
          icon="ph:file-text"
          :label="$t('quote_request.open')"
          class="cart__quote"
          data-testid="cart-quote"
          :disable="cartStore.items.length === 0 || cartStore.mutating"
          @click="quoteDialog = true"
        />
        <q-btn
          outline
          color="primary"
          :label="$t('cart.continue')"
          class="cart__continue"
          :to="{ name: 'catalogue' }"
        />
        <button
          type="button"
          class="text-link cart__clear"
          :disabled="cartStore.mutating"
          @click="clearCart"
        >
          {{ $t('cart.clear') }}
        </button>
      </aside>
    </div>

    <section
      v-if="related.length > 0"
      class="cart__related"
      aria-labelledby="cart-related-title"
      data-testid="cart-related"
    >
      <h2 id="cart-related-title" class="cart__related-title">{{ $t('cart.complete_setup') }}</h2>
      <div class="product-grid">
        <ProductCard
          v-for="item in related"
          :key="item.id"
          :product="item"
          @add-to-cart="addRelatedToCart"
        />
      </div>
    </section>
    <QuoteRequestDialog v-model="quoteDialog" />
  </q-page>
</template>

<script setup lang="ts">
import { usePageMeta } from '@/composables/usePageMeta';
import { useI18n } from 'vue-i18n';
import AppNotice from '@app/ui/AppNotice.vue';
import { computed, onMounted, ref, watch } from 'vue';
import { useRouter } from 'vue-router';
import { useCartStore } from '@/stores/cart';
import { useCurrencyStore } from '@/stores/currency';
import ProductImage from '@/components/ProductImage.vue';
import ProductCard from '@/components/ProductCard.vue';
import ShippingEstimate from '@/components/ShippingEstimate.vue';
import { coveredByLocalStock } from '@/utils/deliveryEstimate';
import { getRelatedToProducts } from '@/api/products';
import { listImportModes, type ImportMode } from '@/api/cart';
import QuoteRequestDialog from '@/components/QuoteRequestDialog.vue';
import CartPriceNotice from '@/components/CartPriceNotice.vue';
import { checkCartPacks, type PackCartCheck } from '@/api/packs';
import { useShopModulesStore } from '@/stores/shopModules';
import type { components } from '@app/api-types';
import { getProductRoute } from '@/utils/productRoute';

const { t } = useI18n();
const cartStore = useCartStore();
const shopModules = useShopModulesStore();
const quoteDialog = ref(false);

// Configurations held whole (lot D2): their discount, estimated by the
// server from the cart's lines; the checkout bills the real one.
const packDiscounts = ref<PackCartCheck['packs']>([]);
let packTimer: ReturnType<typeof setTimeout> | null = null;
watch(
  () => cartStore.items.map((item) => `${item.product_id}:${item.quantity}`).join('|'),
  () => {
    if (packTimer) clearTimeout(packTimer);
    packTimer = setTimeout(() => void refreshPackDiscounts(), 300);
  },
  { immediate: true },
);
async function refreshPackDiscounts() {
  const items = cartStore.items.map((item) => ({
    product_id: item.product_id,
    quantity: item.quantity,
    import_service_level: item.import_service_level ?? null,
  }));
  if (!items.length || import.meta.env.QUASAR_SERVER) {
    packDiscounts.value = [];
    return;
  }
  try {
    packDiscounts.value = (await checkCartPacks(items)).packs;
  } catch {
    packDiscounts.value = []; // an estimate: the cart stands without it
  }
}
const currencyStore = useCurrencyStore();
const router = useRouter();

function parseMoney(raw: string): number {
  const value = Number.parseFloat(raw);
  return Number.isFinite(value) ? value : 0;
}

function moneyLabel(raw: string): string {
  return currencyStore.format(parseMoney(raw));
}

function moneyNumberLabel(amount: number): string {
  return currencyStore.format(amount);
}

function fallbackProductName(productId: string): string {
  return t('cart.product_n', { id: productId.slice(0, 8) });
}

async function loadCart() {
  await cartStore.loadCart();
}

// --- Import mode of the cart (rapide, économique…) -------------------------
const importModes = ref<ImportMode[]>([]);
/** The lines whose price follows the import mode: an article of the shop's
 * warehouse, a domestic one, a fixed price or a service has no mode to choose. */
const importedItems = computed(() =>
  cartStore.items.filter((item) => cartStore.isImportPriced(item.product_id)),
);
/** Every imported line is in our warehouse already: the mode still sets its
 * price, not its delay (it travels on no import route). */
const importedFromLocalStock = computed(() =>
  coveredByLocalStock(
    importedItems.value,
    Object.fromEntries(
      cartStore.detailedItems.map(({ item, product }) => [item.product_id, product ?? undefined]),
    ),
  ),
);
const importModeOptions = computed(() =>
  importModes.value.map((mode) => ({
    value: mode.service_level,
    label:
      mode.eta_days != null && !importedFromLocalStock.value
        ? t('cart.import_mode_option', { label: mode.label, days: mode.eta_days })
        : mode.label,
  })),
);
/** The mode every imported line is priced on; null when they differ. */
const currentImportMode = computed<string | null>(() => {
  const fallback = importModes.value[0]?.service_level ?? null;
  const levels = new Set(importedItems.value.map((item) => item.import_service_level ?? fallback));
  return levels.size === 1 ? ([...levels][0] ?? null) : null;
});
async function changeImportMode(level: string | null) {
  if (!level || level === currentImportMode.value) return;
  await cartStore.setImportMode(level);
}
async function loadImportModes() {
  try {
    importModes.value = await listImportModes();
  } catch {
    importModes.value = []; // no choice offered; lines keep their mode
  }
}

function increaseQuantity(itemId: string, currentQuantity: number) {
  cartStore.updateItemQuantity(itemId, currentQuantity + 1);
}

function decreaseQuantity(itemId: string, currentQuantity: number) {
  if (currentQuantity <= 1) {
    cartStore.removeItem(itemId);
    return;
  }
  cartStore.updateItemQuantity(itemId, currentQuantity - 1);
}

function removeItem(itemId: string) {
  cartStore.removeItem(itemId);
}

function clearCart() {
  cartStore.clearCart();
}

function goToCheckout() {
  void router.push({ name: 'checkout' });
}

// « Complétez votre équipement » (R9 / T7): accessories of what is in the cart.
type RelatedProduct = components['schemas']['ProductPublic'];
const related = ref<RelatedProduct[]>([]);
const cartProductIds = computed(() => cartStore.items.map((item) => item.product_id).sort());
async function loadRelated(ids: string[]) {
  if (ids.length === 0) {
    related.value = [];
    return;
  }
  try {
    related.value = (await getRelatedToProducts(ids)).accessories;
  } catch {
    related.value = [];
  }
}
watch(
  () => cartProductIds.value.join(','),
  () => {
    if (import.meta.env.QUASAR_CLIENT) void loadRelated(cartProductIds.value);
  },
  { immediate: true },
);
async function addRelatedToCart(item: RelatedProduct) {
  await cartStore.addItem(item.id, 1, item);
}

onMounted(async () => {
  await Promise.all([loadCart(), loadImportModes()]);
});

// R8 / U6 : a cart is private — never indexed.
usePageMeta(() => ({ title: t('cart.title'), noindex: true }));
</script>

<style scoped lang="scss">
.cart-line__unavailable {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 8px 0 0;
  color: var(--n-warn);
  font-size: 14px;
}

.cart-line--unavailable .cart-line__media {
  opacity: 0.6;
}

.cart__blocked {
  margin: 16px 0 0;
  color: var(--n-warn);
  font-size: 14px;
}

.cart__quote {
  width: 100%;
  margin-top: 8px;
}

.cart__import-mode {
  margin: 12px 0 4px;
}

.cart {
  padding-top: 32px;
  padding-bottom: 96px;
}

.cart__head {
  display: flex;
  align-items: baseline;
  gap: 14px;
  margin-bottom: 28px;
}

.cart__notice {
  margin-bottom: 24px;
}

.cart__layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 380px;
  gap: 64px;
  align-items: start;

  @media (max-width: 1023px) {
    grid-template-columns: minmax(0, 1fr);
    gap: 40px;
  }
}

.cart__lines {
  margin: 0;
  padding: 0;
  list-style: none;
  border-top: 1px solid var(--n-line);
}

.cart-line {
  padding: 24px 0;
  display: flex;
  gap: 20px;
  border-bottom: 1px solid var(--n-line);

  @media (max-width: 599px) {
    gap: 14px;
    flex-wrap: wrap;
  }
}

.cart-line__media {
  flex-shrink: 0;
  width: 112px;
  display: block;

  @media (max-width: 599px) {
    width: 80px;
  }
}

.cart-line__skeleton {
  width: 112px;
  height: 112px;
  border-radius: var(--n-radius);
}

.cart-line__body {
  flex-grow: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;

  @media (max-width: 599px) {
    flex-basis: calc(100% - 94px);
  }
}

.cart-line__brand {
  font-size: 13px;
  color: var(--n-ink-2);
}

.cart-line__name {
  font-size: 15px;
  font-weight: 500;
  line-height: 1.35;
  color: var(--n-ink);
  text-decoration: none;

  &:hover {
    color: var(--n-accent);
  }
}

.cart-line__meta {
  font-size: 12px;
  color: var(--n-ink-3);
}

.cart-line__controls {
  margin-top: 12px;
  display: flex;
  align-items: center;
  gap: 20px;
}

.cart-line__total {
  flex-shrink: 0;
  font-size: 16px;
  font-weight: 600;
  white-space: nowrap;

  @media (max-width: 599px) {
    margin-left: 94px;
  }
}

.qty {
  height: 40px;
  display: flex;
  align-items: center;
  border: 1px solid var(--n-line-2);
  border-radius: var(--n-radius);
}

.qty__btn {
  width: 40px;
  height: 38px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: var(--n-radius);
  background: transparent;
  color: var(--n-ink);
  cursor: pointer;

  &:hover:not(:disabled) {
    background: var(--n-tile);
  }

  &:disabled {
    color: var(--n-line-2);
    cursor: default;
  }
}

.qty__value {
  min-width: 28px;
  text-align: center;
  font-size: 14px;
  font-weight: 500;
}

.cart__summary {
  position: sticky;
  top: 88px;
  padding: 24px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  border-radius: var(--n-radius);
  background: var(--n-tile);

  @media (max-width: 1023px) {
    position: static;
  }
}

.cart__summary-title {
  margin: 0 0 4px;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.3;
}

.cart__row {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  font-size: 14px;
  color: var(--n-ink-2);

  &--credit {
    color: var(--n-ok);
  }

  &--total {
    padding-top: 12px;
    border-top: 1px solid var(--n-line-2);
    color: var(--n-ink);

    .font-mono {
      font-size: 20px;
      font-weight: 600;
    }
  }
}

.cart__note {
  margin: 0;
  font-size: 13px;
  color: var(--n-ink-3);
}

.cart__checkout,
.cart__continue {
  min-height: 48px;
}

.cart__checkout {
  margin-top: 8px;
}

.cart__clear {
  align-self: center;
  margin-top: 4px;
}

.cart__empty {
  padding: 80px 16px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  text-align: center;

  h2 {
    margin: 8px 0 0;
    font-size: 20px;
    font-weight: 600;
    line-height: 1.3;
  }

  p {
    margin: 0 0 16px;
    color: var(--n-ink-2);
  }

  .q-btn {
    min-height: 48px;
    padding: 0 24px;
  }
}

.cart__related {
  margin-top: 48px;
}

.cart__related-title {
  margin: 0 0 8px;
  font-size: 20px;
  font-weight: 600;
}
</style>
