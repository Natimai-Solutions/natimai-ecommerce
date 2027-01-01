<template>
  <q-dialog :model-value="modelValue" @update:model-value="emit('update:modelValue', $event)">
    <q-card class="app-dialog">
      <q-card-section class="app-dialog__head">
        <h2 class="app-dialog__title">
          {{
            context
              ? $t('quote_request.title_about', { name: context.name })
              : $t('quote_request.title')
          }}
        </h2>
        <p class="app-dialog__subtitle">
          {{ context ? $t('quote_request.intro_page') : $t('quote_request.intro') }}
        </p>
      </q-card-section>
      <q-form @submit.prevent="submit">
        <q-card-section class="q-pt-none">
          <AppNotice v-if="error" dense tone="error" class="q-mb-md">{{ error }}</AppNotice>
          <ul v-if="context && lines.length" class="quote-lines" data-testid="quote-lines">
            <li v-for="line in lines" :key="line.product_id" class="quote-lines__row">
              <span class="quote-lines__name">{{ line.name }}</span>
              <q-input
                v-model.number="line.quantity"
                type="number"
                min="1"
                max="9999"
                dense
                outlined
                class="quote-lines__qty"
                :aria-label="$t('quote_request.quantity_of', { name: line.name })"
              />
              <q-btn
                flat
                round
                dense
                icon="ph:x"
                :aria-label="$t('quote_request.remove_line', { name: line.name })"
                @click="removeLine(line.product_id)"
              />
            </li>
          </ul>
          <template v-if="!authStore.isAuthenticated">
            <q-input
              v-model="email"
              type="email"
              :label="$t('quote_request.email')"
              outlined
              dense
              autocomplete="email"
              class="q-mb-sm"
              data-testid="quote-email"
              :rules="[
                (v) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v) || $t('quote_request.email_invalid'),
              ]"
            />
            <q-input
              v-model="name"
              :label="$t('quote_request.name')"
              outlined
              dense
              autocomplete="name"
              class="q-mb-sm"
            />
            <q-input
              v-model="phone"
              type="tel"
              :label="$t('quote_request.phone')"
              outlined
              dense
              autocomplete="tel"
              class="q-mb-sm"
            />
          </template>
          <q-input
            v-model="shippingAddress"
            :label="$t('quote_request.address')"
            outlined
            dense
            autogrow
            autocomplete="street-address"
            class="q-mb-sm"
          />
          <q-input
            v-model="notes"
            type="textarea"
            :label="needRequired ? $t('quote_request.need') : $t('quote_request.notes')"
            :hint="context ? $t('quote_request.need_hint') : $t('quote_request.notes_hint')"
            :rules="
              needRequired ? [(v: string) => !!v.trim() || $t('quote_request.need_missing')] : []
            "
            outlined
            dense
            autogrow
            maxlength="2000"
            data-testid="quote-notes"
          />
          <div v-if="!authStore.isAuthenticated && captcha.enabled.value" ref="captchaEl" />
        </q-card-section>
        <q-card-actions align="right">
          <q-btn v-close-popup flat no-caps :label="$t('common.cancel')" />
          <q-btn
            type="submit"
            unelevated
            no-caps
            color="primary"
            :label="$t('quote_request.send')"
            :loading="sending"
            :disable="sending || (!authStore.isAuthenticated && !captcha.ready.value)"
            data-testid="quote-send"
          />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';

import AppNotice from '@app/ui/AppNotice.vue';
import type { Address } from '@/api/addresses';
import { createDirectQuoteRequest, createQuoteRequest, replaceMyCartItems } from '@/api/cart';
import { useTurnstile } from '@/composables/useTurnstile';
import { useAuthStore } from '@/stores/auth';
import { useCartStore } from '@/stores/cart';
import { apiErrorMessage } from '@/utils/errors';

/**
 * « Demander un devis » from the cart. The request, its admin screen, the
 * PDF, the e-mail and « Commander ce devis » all existed; nothing in the
 * storefront let a customer ask for one (functional audit, November 2026).
 *
 * Signed in: the cart is sent as it is and the quote lands in « Mes devis ».
 * A visitor leaves an e-mail (and passes the captcha); the quote is e-mailed.
 *
 * With a `context` (a brand, product, configuration or article page) the cart is left
 * alone: the request carries the need and the articles given in `items`,
 * which the customer may change or remove; the server prices them.
 */
export interface QuoteContextRef {
  type: 'brand' | 'product' | 'pack' | 'article';
  id: string;
  name: string;
}
export interface QuoteDialogItem {
  product_id: string;
  name: string;
  quantity: number;
  import_service_level?: string | null;
}
const props = defineProps<{
  modelValue: boolean;
  context?: QuoteContextRef | null;
  items?: QuoteDialogItem[];
  /** Saved address of the checkout the delivery is asked to. */
  address?: Address | null;
}>();
const emit = defineEmits<{ 'update:modelValue': [open: boolean] }>();

const { t, locale } = useI18n();
const router = useRouter();
const authStore = useAuthStore();
const cartStore = useCartStore();
const captcha = useTurnstile();
const captchaEl = ref<HTMLElement | null>(null);
watch(captchaEl, (el) => void captcha.mount(el, locale.value));

const email = ref('');
const name = ref('');
const phone = ref('');
const shippingAddress = ref('');
const notes = ref('');
const sending = ref(false);
const error = ref<string | null>(null);
const lines = ref<QuoteDialogItem[]>([]);

// Opened again from another page or quantity: start from what it gives.
watch(
  () => props.modelValue,
  (open) => {
    if (!open) return;
    lines.value = (props.items ?? []).map((item) => ({ ...item }));
    if (props.address) {
      const { street, postal_code, city, state, country } = props.address;
      shippingAddress.value = [street, `${postal_code} ${city}`.trim(), state, country]
        .filter(Boolean)
        .join(', ');
    }
  },
  { immediate: true },
);

/** From a page without any article, the need is the request. */
const needRequired = computed(() => !!props.context && lines.value.length === 0);

function removeLine(productId: string) {
  lines.value = lines.value.filter((line) => line.product_id !== productId);
}

async function submitFromPage(context: QuoteContextRef) {
  const visitor = !authStore.isAuthenticated;
  try {
    await createDirectQuoteRequest(
      {
        context_type: context.type,
        context_id: context.id,
        items: lines.value.map((line) => ({
          product_id: line.product_id,
          quantity: Math.min(9999, Math.max(1, Math.round(Number(line.quantity) || 1))),
          import_service_level: line.import_service_level ?? null,
        })),
        notes: notes.value.trim() || null,
        shipping_address: shippingAddress.value.trim() || null,
        customer_email: visitor ? email.value.trim() : null,
        customer_name: visitor ? name.value.trim() || null : null,
        customer_phone: visitor ? phone.value.trim() || null : null,
      },
      visitor ? captcha.headers() : {},
    );
  } finally {
    // A Turnstile token is single-use, refused or not: a retry needs a new one.
    if (visitor) captcha.reset();
  }
  emit('update:modelValue', false);
  await router.push({
    name: 'cart-quote-confirmation',
    query: {
      from: 'page',
      ...(visitor ? { email: email.value.trim().toLowerCase() } : {}),
    },
  });
}

async function submit() {
  sending.value = true;
  error.value = null;
  try {
    if (props.context) {
      await submitFromPage(props.context);
      return;
    }
    if (authStore.isAuthenticated) {
      // The quote is made from the account's server cart: send it first.
      await replaceMyCartItems({
        items: cartStore.items.map((item) => ({
          product_id: item.product_id,
          quantity: item.quantity,
          import_service_level: item.import_service_level ?? null,
        })),
      });
      await createQuoteRequest({
        shipping_address_id: props.address?.id ?? null,
        shipping_address: shippingAddress.value.trim() || null,
        notes: notes.value.trim() || null,
      });
      emit('update:modelValue', false);
      await router.push({ name: 'cart-quote-confirmation' });
      return;
    }
    const sent = await cartStore.sendQuoteByEmail({
      customer_email: email.value,
      customer_name: name.value.trim() || null,
      customer_phone: phone.value.trim() || null,
      shipping_address: shippingAddress.value.trim() || null,
      notes: notes.value.trim() || null,
      headers: captcha.headers(),
    });
    captcha.reset(); // a Turnstile token is single-use
    if (!sent) {
      error.value = cartStore.error ?? t('quote_request.failed');
      return;
    }
    emit('update:modelValue', false);
    await router.push({
      name: 'cart-quote-confirmation',
      query: { email: email.value.trim().toLowerCase() },
    });
  } catch (err) {
    error.value = apiErrorMessage(err) ?? t('quote_request.failed');
  } finally {
    sending.value = false;
  }
}
</script>

<style scoped lang="scss">
.quote-lines {
  list-style: none;
  margin: 0 0 12px;
  padding: 0;
}
.quote-lines__row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 0;
}
.quote-lines__name {
  flex: 1;
  min-width: 0;
  font-size: 14px;
}
.quote-lines__qty {
  width: 84px;
}
.app-dialog__subtitle {
  margin: 6px 0 0;
  color: var(--n-ink-2);
  font-size: 14px;
}
</style>
