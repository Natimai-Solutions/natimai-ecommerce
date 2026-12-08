<template>
  <!-- The live region stays mounted, empty until a price moves: a region
       inserted already filled is often not announced. -->
  <div
    role="status"
    aria-live="polite"
    :aria-label="$t('cart.price_changed_region')"
    class="cart-price-notice"
    :class="{ 'cart-price-notice--empty': lines.length === 0 }"
  >
    <AppNotice
      v-if="lines.length > 0"
      tone="info"
      :dense="dense"
      silent
      data-testid="cart-price-notice"
    >
      <template v-if="lines.length === 1 && lines[0]">
        {{
          $t(lines[0].down ? 'cart.price_down_one' : 'cart.price_up_one', {
            name: lines[0].name,
            from: lines[0].from,
            to: lines[0].to,
          })
        }}
      </template>
      <template v-else>
        <p class="cart-price-notice__title">{{ $t('cart.price_changed_many') }}</p>
        <ul class="cart-price-notice__lines">
          <li v-for="line in lines" :key="line.productId">
            {{ $t('cart.price_changed_line', { name: line.name, from: line.from, to: line.to }) }}
          </li>
        </ul>
        <p class="cart-price-notice__note">{{ $t('cart.price_changed_note') }}</p>
      </template>
      <template #action>
        <q-btn
          flat
          dense
          :label="$t('cart.price_changed_dismiss')"
          :aria-label="$t('cart.price_changed_dismiss_aria')"
          @click="cartStore.dismissPriceChanges()"
        />
      </template>
    </AppNotice>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import AppNotice from '@app/ui/AppNotice.vue';
import { useCartStore } from '@/stores/cart';
import { useCurrencyStore } from '@/stores/currency';
import { priceNoticeLines } from '@/utils/cartPriceNotice';

/** The lines whose price moved since the customer last saw the cart. */
withDefaults(defineProps<{ dense?: boolean }>(), { dense: false });

const { t } = useI18n();
const cartStore = useCartStore();
const currencyStore = useCurrencyStore();

const lines = computed(() =>
  priceNoticeLines(
    cartStore.priceChanges,
    (productId) =>
      cartStore.detailedItems.find((e) => e.item.product_id === productId)?.product?.name,
    (amount) => currencyStore.format(amount),
    (productId) => t('cart.product_n', { id: productId.slice(0, 8) }),
  ),
);
</script>

<style scoped>
/* Empty, the region takes no room: the margins its parent gives the notice
   apply only once there is one (two classes: above the parent's one). */
.cart-price-notice.cart-price-notice--empty {
  margin: 0;
}

.cart-price-notice__title,
.cart-price-notice__note {
  margin: 0;
}

.cart-price-notice__lines {
  margin: 4px 0;
  padding-left: 18px;
}
</style>
