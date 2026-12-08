<template>
  <q-page class="pack page-container">
    <div v-if="store.loading && !store.pack" class="pack__head" aria-busy="true">
      <q-skeleton type="rect" width="320px" height="200px" />
      <div class="col">
        <q-skeleton type="text" width="50%" height="36px" />
        <q-skeleton type="text" width="80%" />
      </div>
    </div>

    <div v-else-if="store.error" class="pack__missing">
      <h1 class="pack__title">
        {{ store.error === 'not_found' ? $t('pack.not_found') : $t('pack.load_failed') }}
      </h1>
      <q-btn
        unelevated
        no-caps
        color="primary"
        :label="$t('brand.see_catalogue')"
        to="/catalogue"
      />
    </div>

    <template v-else-if="pack">
      <nav class="pack__crumbs text-subtle" :aria-label="$t('pack.breadcrumb')">
        <router-link to="/catalogue">{{ $t('layout.catalogue') }}</router-link>
        <template v-if="pack.brand_slug">
          <span aria-hidden="true"> / </span>
          <router-link :to="{ name: 'brand', params: { slug: pack.brand_slug } }">{{
            pack.brand_name
          }}</router-link>
        </template>
      </nav>

      <header class="pack__head">
        <img
          v-if="pack.image"
          class="pack__image"
          :src="pack.image.src"
          :srcset="pack.image.srcset ?? undefined"
          sizes="(max-width: 599px) 100vw, 360px"
          :width="pack.image.width ?? undefined"
          :height="pack.image.height ?? undefined"
          alt=""
        />
        <div class="pack__intro">
          <p class="pack__kicker">{{ $t('pack.kicker') }}</p>
          <h1 class="pack__title">{{ pack.name }}</h1>
          <p v-if="pack.summary" class="pack__summary">{{ pack.summary }}</p>
          <p class="pack__price" data-testid="pack-price">
            <template v-if="pack.price_from != null">
              <span class="pack__from">{{ $t('pack.from') }}</span>
              <span class="font-mono">{{ currency.format(totalShown) }}</span>
              <span class="pack__tax">{{ $t('product.incl_tax') }}</span>
            </template>
            <template v-else>{{ $t('pack.on_quote') }}</template>
          </p>
          <p class="pack__state" :class="{ 'pack__state--wait': !pack.available }">
            <q-icon :name="pack.available ? 'ph:check-circle' : 'ph:clock'" size="18px" />
            {{ pack.available ? $t('pack.available') : $t('pack.to_confirm') }}
          </p>
          <p v-if="pack.lead_days != null" class="pack__lead text-subtle" data-testid="pack-lead">
            <q-icon name="ph:truck" size="18px" />
            {{ $t('pack.lead_days', { n: pack.lead_days }, pack.lead_days) }}
          </p>
          <p v-if="discountPct > 0" class="pack__deal" data-testid="pack-discount">
            {{ $t('pack.discount', { pct: discountPct }) }}
          </p>
          <div class="pack__actions">
            <q-btn
              v-if="canBuy"
              unelevated
              no-caps
              color="primary"
              icon="ph:shopping-bag"
              :label="$t('pack.add_to_cart')"
              :loading="adding"
              data-testid="pack-add-to-cart"
              @click="addToCart"
            />
            <q-btn
              v-if="quotesOn"
              :unelevated="!canBuy"
              :outline="canBuy"
              no-caps
              color="primary"
              icon="ph:file-text"
              :label="$t('pack.request_quote')"
              data-testid="pack-request-quote"
              @click="quoteDialog = true"
            />
            <AskButton
              v-else-if="!canBuy"
              primary
              :label="$t('pack.contact_us')"
              topic="pre_sale"
              :subject="pack.name"
            />
          </div>
          <AppNotice v-if="quoteOptionChosen" dense tone="info" class="q-mt-sm">{{
            $t(quotesOn ? 'pack.quote_for_options' : 'pack.quote_for_options_contact')
          }}</AppNotice>
          <AppNotice v-if="addError" dense tone="error" class="q-mt-sm">{{ addError }}</AppNotice>
        </div>
      </header>

      <section class="pack__parts" aria-labelledby="pack-parts-title">
        <h2 id="pack-parts-title" class="pack__section-title">{{ $t('pack.parts') }}</h2>
        <ul class="parts" data-testid="pack-lines">
          <li
            v-for="line in pack.lines"
            :key="line.product.id"
            class="part"
            :class="{ 'part--option': line.is_optional }"
          >
            <q-checkbox
              v-if="line.is_optional"
              v-model="chosen"
              :val="line.product.id"
              dense
              :aria-label="$t('pack.add_option', { name: line.product.name })"
            />
            <q-icon v-else name="ph:check" size="20px" class="part__check" />
            <ProductImage
              class="part__image"
              :src="line.product.image_url ?? line.product.supplier_image_url"
              :alt="line.product.name"
            />
            <div class="part__body">
              <router-link :to="packLineRoute(line)" class="part__name">{{
                line.product.name
              }}</router-link>
              <span v-if="line.note" class="part__note">{{ line.note }}</span>
              <span v-if="line.is_optional" class="part__note">{{ $t('pack.option') }}</span>
              <span
                v-if="line.is_optional && !isBuyable(line)"
                class="part__note part__note--quote"
                data-testid="pack-option-quote"
                >{{ $t(quotesOn ? 'pack.option_quote' : 'pack.option_quote_contact') }}</span
              >
            </div>
            <span class="part__qty font-mono">× {{ line.quantity }}</span>
            <span class="part__price font-mono">{{ linePrice(line) }}</span>
          </li>
        </ul>
        <p v-if="!pack.complete" class="text-subtle">{{ $t('pack.incomplete') }}</p>
      </section>

      <!-- eslint-disable-next-line vue/no-v-html -- nettoyé par DOMPurify -->
      <div v-if="descriptionHtml" class="pack__description" v-html="descriptionHtml" />

      <QuoteRequestDialog
        v-if="quotesOn"
        v-model="quoteDialog"
        :context="{ type: 'pack', id: pack.id, name: pack.name }"
        :items="quoteItems"
      />
    </template>
  </q-page>
</template>

<script lang="ts">
import { defineComponent } from 'vue';

// Server render: the configuration is loaded before setup, so the title and
// description `useMeta` computes are its own.
export default defineComponent({
  async preFetch({ store, currentRoute }) {
    if (!import.meta.env.QUASAR_SERVER) return;
    const slug = currentRoute.params['slug'];
    if (typeof slug !== 'string') return;
    const [{ usePackPageStore }, { currentRequestScope, markNotFoundIf }] = await Promise.all([
      import('@/stores/packPage'),
      import('@/ssr/requestScope'),
    ]);
    const page = usePackPageStore(store);
    await page.load(slug, currentRequestScope()?.locale ?? 'fr');
    // Missing (or no longer published): the server answers 404, not 200.
    markNotFoundIf(page.error);
  },
});
</script>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useMeta } from 'quasar';
import DOMPurify from 'isomorphic-dompurify';
import { useI18n } from 'vue-i18n';
import { useRoute } from 'vue-router';

import AppNotice from '@app/ui/AppNotice.vue';
import ProductImage from '@/components/ProductImage.vue';
import AskButton from '@/components/AskButton.vue';
import QuoteRequestDialog, { type QuoteDialogItem } from '@/components/QuoteRequestDialog.vue';
import type { PackPage } from '@/api/packs';
import { useCartStore } from '@/stores/cart';
import { useCurrencyStore } from '@/stores/currency';
import { useUiStore } from '@/stores/ui';
import { usePackPageStore } from '@/stores/packPage';
import { useShopModulesStore } from '@/stores/shopModules';
import { packLineRoute } from '@/utils/productRoute';
import { breadcrumbList, jsonLd, NOINDEX } from '@/utils/seo';
import { useLocaleLinks, usePageLocale } from '@/composables/usePageMeta';
import { useShopPlace } from '@/composables/useShopPlace';
import { localText } from '@/utils/localSeo';

type PackLine = PackPage['lines'][number];

const { t, locale } = useI18n();
const route = useRoute();
const store = usePackPageStore();
const currency = useCurrencyStore();
const shopModules = useShopModulesStore();
const quoteDialog = ref(false);
/** Without the quote module, no quote button nor dialog (« Contact us » when
 * the configuration cannot be bought directly either). */
const quotesOn = computed(() => shopModules.isOn('quotes'));
const cartStore = useCartStore();
const uiStore = useUiStore();
const adding = ref(false);
const addError = ref<string | null>(null);
/** The options ticked by the customer (product ids). */
const chosen = ref<string[]>([]);

const pack = computed(() => store.pack);
const slug = computed(() => (typeof route.params.slug === 'string' ? route.params.slug : ''));

function price(line: PackLine): number {
  return parseFloat(line.product.base_price) * line.quantity;
}
function linePrice(line: PackLine): string {
  const value = price(line);
  return value > 0 ? currency.format(value) : t('pack.on_quote_short');
}

/** « À partir de » plus the options ticked. */
const totalShown = computed(() => {
  const base = parseFloat(String(pack.value?.price_from ?? 0));
  const options = (pack.value?.lines ?? [])
    .filter((line) => line.is_optional && chosen.value.includes(line.product.id))
    .reduce((sum, line) => sum + price(line), 0);
  return base + options;
});

/** The required components and the options ticked go to the quote. */
const quoteItems = computed<QuoteDialogItem[]>(() =>
  (pack.value?.lines ?? [])
    .filter((line) => !line.is_optional || chosen.value.includes(line.product.id))
    .map((line) => ({
      product_id: line.product.id,
      name: line.product.name,
      quantity: line.quantity,
    })),
);

const discountPct = computed(() => Number(pack.value?.discount_pct ?? 0));

/** The server says whether a line can go in a cart from this page (not on
 * quote, its price shown, no variant to choose); otherwise it goes through a
 * quote request. */
function isBuyable(line: PackLine): boolean {
  return line.buyable !== false;
}

/** An option ticked that cannot be bought directly. */
const quoteOptionChosen = computed(() =>
  (pack.value?.lines ?? []).some(
    (line) => line.is_optional && chosen.value.includes(line.product.id) && !isBuyable(line),
  ),
);

/** Bought directly (lot D2): whole, priced, orderable, nothing on quote —
 * the options ticked included. */
const canBuy = computed(
  () =>
    !!pack.value &&
    pack.value.complete &&
    pack.value.available &&
    !pack.value.on_quote &&
    pack.value.price_from != null &&
    pack.value.lines.every((line) => line.is_optional || isBuyable(line)) &&
    !quoteOptionChosen.value,
);

/** The required components and the options ticked go in the cart; the
 * checkout grants the discount while the cart holds them all. */
async function addToCart() {
  if (!pack.value) return;
  adding.value = true;
  addError.value = null;
  try {
    const lines = pack.value.lines.filter(
      (line) => !line.is_optional || chosen.value.includes(line.product.id),
    );
    for (const line of lines) {
      const ok = await cartStore.addItem(line.product.id, line.quantity, line.product);
      if (!ok) {
        addError.value = cartStore.error ?? t('catalogue.add_failed');
        return;
      }
    }
    uiStore.openCartDrawer(lines[0]?.product.id ?? null);
  } finally {
    adding.value = false;
  }
}

/** Written in the back-office, never shown unclean (server render included). */
const descriptionHtml = computed(() => {
  const raw = pack.value?.description;
  return raw ? DOMPurify.sanitize(raw) : '';
});

async function load() {
  chosen.value = [];
  await store.load(slug.value, locale.value);
}

const pageLang = usePageLocale();
const localizedLinks = useLocaleLinks();
const place = useShopPlace();
useMeta(() => {
  const shop = shopModules.config.shop_name || 'Natimai';
  const current = pack.value;
  if (!current) return { title: t('pack.not_found'), meta: NOINDEX };
  const description =
    current.summary ||
    localText(t, 'pack.meta_description', place.value, { name: current.name, shop });
  const path = `/configuration/${current.slug}`;
  const localized = localizedLinks(path);
  const crumbs = [{ name: t('layout.catalogue'), path: '/catalogue' }];
  if (current.brand_slug && current.brand_name) {
    crumbs.push({ name: current.brand_name, path: `/marque/${current.brand_slug}` });
  }
  crumbs.push({ name: current.name, path });
  const breadcrumb = breadcrumbList(crumbs, pageLang.value);
  return {
    title: t('pack.meta_title', { name: current.name, shop }),
    meta: {
      description: { name: 'description', content: description },
      ogTitle: { property: 'og:title', content: current.name },
      ogDescription: { property: 'og:description', content: description },
      ...(current.image ? { ogImage: { property: 'og:image', content: current.image.src } } : {}),
    },
    link: localized?.link ?? {},
    script: breadcrumb ? { ldBreadcrumb: jsonLd(breadcrumb) } : {},
  };
});

onMounted(load);
watch([slug, locale], load);
</script>

<style scoped lang="scss">
.pack {
  padding-top: 24px;
  padding-bottom: 48px;
}

.pack__crumbs {
  margin-bottom: 16px;
  font-size: 14px;

  a {
    color: inherit;
  }
}

.pack__head {
  display: flex;
  gap: 28px;
  align-items: flex-start;
  margin-bottom: 32px;
}

.pack__image {
  width: 360px;
  max-width: 100%;
  height: auto;
  flex: none;
  border-radius: 12px;
  border: 1px solid var(--n-line);
  background: var(--n-paper);
  object-fit: contain;
}

.pack__intro {
  min-width: 0;
}

.pack__kicker {
  margin: 0 0 4px;
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--n-ink-2);
}

.pack__title {
  margin: 0;
  font-size: 32px;
  font-weight: 600;
  line-height: 1.15;
  letter-spacing: -0.025em;
}

.pack__summary {
  margin: 10px 0 0;
  max-width: 60ch;
  color: var(--n-ink-2);
}

.pack__price {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin: 18px 0 0;
  font-size: 26px;
  font-weight: 600;
}

.pack__from,
.pack__tax {
  font-size: 14px;
  font-weight: 400;
  color: var(--n-ink-2);
}

.pack__state {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 8px 0 0;
  font-size: 14px;
  color: var(--n-ok);
}

.pack__state--wait {
  color: var(--n-ink-2);
}

.pack__lead {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 6px 0 0;
  font-size: 14px;
}

.pack__deal {
  margin: 6px 0 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--n-ok);
}

.pack__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 20px;
}

.pack__section-title {
  margin: 0 0 12px;
  font-size: 22px;
  font-weight: 600;
}

.parts {
  list-style: none;
  margin: 0 0 12px;
  padding: 0;
  border: 1px solid var(--n-line);
  border-radius: 12px;
}

.part {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 12px 16px;

  & + & {
    border-top: 1px solid var(--n-line);
  }
}

.part--option {
  background: var(--n-paper);
}

.part__check {
  color: var(--n-ink-2);
}

.part__image {
  width: 56px;
  height: 56px;
  flex: none;
}

.part__body {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
}

.part__name {
  color: inherit;
  font-weight: 600;
  text-decoration: none;
}

.part__note {
  font-size: 13px;
  color: var(--n-ink-2);
}

.part__note--quote {
  font-style: italic;
}

.part__qty {
  color: var(--n-ink-2);
}

.part__price {
  min-width: 110px;
  text-align: right;
}

.pack__description {
  max-width: 70ch;
  margin-top: 32px;
  color: var(--n-ink-2);
  line-height: 1.6;
}

.pack__missing {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 16px;
}

@media (max-width: 599px) {
  .pack__head {
    flex-direction: column;
  }

  .pack__title {
    font-size: 26px;
  }

  .part {
    flex-wrap: wrap;
  }

  .part__price {
    min-width: 0;
  }
}
</style>
