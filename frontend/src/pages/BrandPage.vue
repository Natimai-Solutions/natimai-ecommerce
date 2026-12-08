<template>
  <q-page class="brand page-container">
    <div v-if="page.loading && !page.brand" class="brand__head" aria-busy="true">
      <q-skeleton type="rect" width="96px" height="96px" />
      <div class="col">
        <q-skeleton type="text" width="40%" height="36px" />
        <q-skeleton type="text" width="70%" />
      </div>
    </div>

    <div v-else-if="page.error" class="brand__missing">
      <h1 class="brand__title">
        {{ page.error === 'not_found' ? $t('brand.not_found') : $t('brand.load_failed') }}
      </h1>
      <q-btn
        unelevated
        no-caps
        color="primary"
        :label="$t('brand.see_catalogue')"
        to="/catalogue"
      />
    </div>

    <template v-else-if="page.brand">
      <img
        v-if="page.brand.hero"
        class="brand__hero"
        :src="page.brand.hero.src"
        :srcset="page.brand.hero.srcset ?? undefined"
        sizes="(max-width: 1279px) 100vw, 1280px"
        :width="page.brand.hero.width ?? undefined"
        :height="page.brand.hero.height ?? undefined"
        alt=""
        fetchpriority="high"
      />
      <header class="brand__head">
        <img
          v-if="page.brand.logo"
          class="brand__logo"
          :src="page.brand.logo.src"
          :srcset="page.brand.logo.srcset ?? undefined"
          sizes="96px"
          :width="page.brand.logo.width ?? undefined"
          :height="page.brand.logo.height ?? undefined"
          :alt="page.brand.name"
        />
        <div class="brand__intro">
          <h1 class="brand__title">{{ page.brand.name }}</h1>
          <p v-if="page.brand.description" class="brand__text">{{ page.brand.description }}</p>
          <p class="brand__count text-subtle">
            {{ $t('brand.count', { n: page.total }, page.total) }}
          </p>
        </div>
      </header>

      <CartErrorToast v-model="cartError" />

      <section
        v-if="page.brand.highlights?.length"
        class="brand__picks"
        aria-labelledby="brand-picks-title"
        data-testid="brand-highlights"
      >
        <h2 id="brand-picks-title" class="brand__section-title">
          {{ $t('brand.picks_title') }}
        </h2>
        <div class="brand__picks-grid">
          <article
            v-for="(pick, index) in page.brand.highlights"
            :key="pick.product.id"
            class="pick"
          >
            <p v-if="pick.label" class="pick__label">{{ pick.label }}</p>
            <ProductCard
              :product="pick.product"
              :eager="index < 2"
              @add-to-cart="onAddToCart"
              @compare-full="cartError = t('compare.full', { max: COMPARE_MAX })"
            />
            <p v-if="pick.pitch" class="pick__pitch">{{ pick.pitch }}</p>
          </article>
        </div>
      </section>

      <section
        v-if="packs.length"
        class="brand__picks"
        aria-labelledby="brand-packs-title"
        data-testid="brand-packs"
      >
        <h2 id="brand-packs-title" class="brand__section-title">
          {{ $t('pack.brand_title') }}
        </h2>
        <div class="brand__packs">
          <PackCard v-for="item in packs" :key="item.id" :pack="item" />
        </div>
      </section>

      <BlogArticlesAside
        :brand-id="page.brand.id"
        :title="$t('blog.brand_aside', { name: page.brand.name })"
        testid="brand-articles"
      />

      <section
        v-if="shopModules.isOn('quotes')"
        class="brand__quote"
        aria-labelledby="brand-quote-title"
        data-testid="brand-quote"
      >
        <div>
          <h2 id="brand-quote-title" class="brand__quote-title">
            {{ page.brand.quote_title || $t('quote_request.brand_title') }}
          </h2>
          <p class="brand__quote-text">
            {{ page.brand.quote_text || $t('quote_request.brand_text') }}
          </p>
        </div>
        <q-btn
          unelevated
          no-caps
          color="primary"
          icon="ph:file-text"
          :label="$t('quote_request.from_page_link')"
          @click="quoteDialog = true"
        />
      </section>
      <QuoteRequestDialog
        v-if="shopModules.isOn('quotes')"
        v-model="quoteDialog"
        :context="{ type: 'brand', id: page.brand.id, name: page.brand.name }"
      />

      <!-- eslint-disable-next-line vue/no-v-html -- nettoyé par DOMPurify -->
      <div v-if="longHtml" class="brand__long" data-testid="brand-long" v-html="longHtml" />

      <h2 v-if="page.products.length" class="brand__section-title">
        {{ $t('brand.all_products', { name: page.brand.name }) }}
      </h2>

      <p v-if="!page.products.length" class="text-subtle">{{ $t('brand.empty') }}</p>
      <div v-else class="product-grid">
        <ProductCard
          v-for="(product, index) in page.products"
          :key="product.id"
          :product="product"
          :eager="index < 2"
          @add-to-cart="onAddToCart"
          @compare-full="cartError = t('compare.full', { max: COMPARE_MAX })"
        />
      </div>

      <div v-if="page.total > page.products.length" class="brand__more">
        <q-btn
          outline
          no-caps
          color="primary"
          :label="$t('brand.see_all', { name: page.brand.name })"
          :to="{ path: '/catalogue', query: { mfr: page.brand.name } }"
        />
      </div>
    </template>
  </q-page>
</template>

<script lang="ts">
import { defineComponent } from 'vue';

// Server render: the brand is loaded before setup, so that the title and
// description `useMeta` computes once are the brand's (lot BR).
export default defineComponent({
  async preFetch({ store, currentRoute }) {
    // In the browser the page loads it itself (in the visitor's language).
    if (!import.meta.env.QUASAR_SERVER) return;
    const slug = currentRoute.params['slug'];
    if (typeof slug !== 'string') return;
    const [{ useBrandPageStore }, { currentRequestScope, markNotFoundIf }] = await Promise.all([
      import('@/stores/brandPage'),
      import('@/ssr/requestScope'),
    ]);
    const page = useBrandPageStore(store);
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
import { useRoute, useRouter } from 'vue-router';
import type { components } from '@app/api-types';

import BlogArticlesAside from '@/components/BlogArticlesAside.vue';
import CartErrorToast from '@/components/CartErrorToast.vue';
import ProductCard from '@/components/ProductCard.vue';
import QuoteRequestDialog from '@/components/QuoteRequestDialog.vue';
import PackCard from '@/components/PackCard.vue';
import { listPacks, type PackSummary } from '@/api/packs';
import { useAuthStore } from '@/stores/auth';
import { useBrandPageStore } from '@/stores/brandPage';
import { useCartStore } from '@/stores/cart';
import { COMPARE_MAX } from '@/stores/compare';
import { useShopModulesStore } from '@/stores/shopModules';
import { useUiStore } from '@/stores/ui';
import { breadcrumbList, jsonLd, localizedUrl, NOINDEX } from '@/utils/seo';
import { useLocaleLinks, usePageLocale } from '@/composables/usePageMeta';
import { useShopPlace } from '@/composables/useShopPlace';
import { localText } from '@/utils/localSeo';
import { getProductRoute } from '@/utils/productRoute';

type ProductPublic = components['schemas']['ProductPublic'];

const { t, locale } = useI18n();
const route = useRoute();
const router = useRouter();
const page = useBrandPageStore();
const authStore = useAuthStore();
const cartStore = useCartStore();
const uiStore = useUiStore();
const shopModules = useShopModulesStore();
const cartError = ref<string | null>(null);
const quoteDialog = ref(false);
/** The brand's configurations (lot D1), loaded in the browser. */
const packs = ref<PackSummary[]>([]);
let packsCall = 0;
async function loadPacks() {
  const call = ++packsCall;
  const id = page.brand?.id;
  if (!id) {
    packs.value = [];
    return;
  }
  try {
    const found = await listPacks({ brand_id: id, limit: 6 });
    // Only the latest call for the brand still shown (a late answer for the
    // previous brand must not fill this one).
    if (call === packsCall && page.brand?.id === id) packs.value = found;
  } catch {
    if (call === packsCall) packs.value = []; // the page stands without them
  }
}
// Names and summaries follow the language; prices follow the customer.
watch([() => page.brand?.id, locale, () => authStore.identity], () => void loadPacks());

/** Written in the back-office, never shown unclean (server render included). */
const longHtml = computed(() => {
  const raw = page.brand?.long_description;
  return raw ? DOMPurify.sanitize(raw) : '';
});

const slug = computed(() => (typeof route.params.slug === 'string' ? route.params.slug : ''));

async function load() {
  await page.load(slug.value, locale.value);
}

async function onAddToCart(product: ProductPublic) {
  cartError.value = null;
  const ok = await cartStore.addItem(product.id, 1, product);
  if (ok) {
    uiStore.openCartDrawer(product.id);
    return;
  }
  cartError.value = cartStore.error ?? t('catalogue.add_failed');
}

const pageLang = usePageLocale();
const localizedLinks = useLocaleLinks();
const place = useShopPlace();
useMeta(() => {
  const shop = shopModules.config.shop_name || 'Natimai';
  const brand = page.brand;
  if (!brand) return { title: t('brand.not_found'), meta: NOINDEX };
  const description =
    brand.description ||
    localText(t, 'brand.meta_description', place.value, { name: brand.name, shop });
  const localized = localizedLinks(`/marque/${brand.slug}`);
  const breadcrumb = breadcrumbList(
    [
      { name: t('layout.brands'), path: '/marques' },
      { name: brand.name, path: `/marque/${brand.slug}` },
    ],
    pageLang.value,
  );
  return {
    title: t('brand.meta_title', { name: brand.name, shop }),
    meta: {
      description: { name: 'description', content: description },
      ogTitle: { property: 'og:title', content: brand.name },
      ogDescription: { property: 'og:description', content: description },
      ...(brand.logo ? { ogImage: { property: 'og:image', content: brand.logo.src } } : {}),
    },
    link: localized?.link ?? {},
    script: {
      ...(breadcrumb ? { ldBreadcrumb: jsonLd(breadcrumb) } : {}),
      ...(brand.highlights?.length
        ? {
            ldPicks: jsonLd({
              '@context': 'https://schema.org',
              '@type': 'ItemList',
              name: t('brand.picks_title'),
              itemListElement: brand.highlights.map((pick, index) => ({
                '@type': 'ListItem',
                position: index + 1,
                name: pick.product.name,
                url: localizedUrl(
                  router.resolve(getProductRoute(pick.product)).href,
                  pageLang.value,
                ),
              })),
            }),
          }
        : {}),
    },
  };
});

onMounted(async () => {
  await load();
  await loadPacks();
});
watch([slug, locale], load);
// The server render is anonymous: a signed-in customer's prices come from the
// browser, and signing in or out on the page — or into another account
// without signing out — reloads them (finding #15).
watch(
  () => authStore.identity,
  () => void load(),
);
</script>

<style scoped lang="scss">
.brand {
  padding-top: 24px;
  padding-bottom: 48px;
}

.brand__head {
  display: flex;
  gap: 20px;
  align-items: center;
  margin-bottom: 28px;
}

.brand__logo {
  width: 96px;
  height: 96px;
  object-fit: contain;
  flex: none;
  border-radius: 8px;
  background: var(--n-paper);
  padding: 8px;
  border: 1px solid var(--n-line);
}

.brand__title {
  margin: 0;
  font-size: 32px;
  font-weight: 600;
  line-height: 1.15;
  letter-spacing: -0.025em;
}

.brand__text {
  margin: 8px 0 0;
  max-width: 70ch;
  color: var(--n-ink-2);
}

.brand__count {
  margin: 6px 0 0;
  font-size: 14px;
}

.brand__hero {
  display: block;
  width: 100%;
  max-height: 320px;
  object-fit: cover;
  border-radius: 12px;
  margin-bottom: 24px;
}

.brand__section-title {
  margin: 0 0 16px;
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.01em;
}

.brand__picks {
  margin-bottom: 36px;
}

.brand__packs {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 20px;
}

.brand__picks-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 20px;
}

.pick {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.pick__label {
  align-self: flex-start;
  margin: 0;
  padding: 2px 10px;
  border-radius: 999px;
  background: var(--n-paper);
  border: 1px solid var(--n-line);
  font-size: 13px;
  font-weight: 600;
}

.pick__pitch {
  margin: 0;
  color: var(--n-ink-2);
  font-size: 14px;
  line-height: 1.5;
}

.brand__long {
  max-width: 70ch;
  margin: 0 0 36px;
  color: var(--n-ink-2);
  line-height: 1.6;

  :deep(p) {
    margin: 0 0 14px;
  }

  :deep(ul),
  :deep(ol) {
    margin: 0 0 14px;
    padding-left: 1.2em;
  }

  // Quasar would make an <h2> 3.75rem: sized like the text they head.
  :deep(h2) {
    margin: 28px 0 10px;
    font-size: 21px;
    font-weight: 600;
    line-height: 1.3;
    letter-spacing: -0.01em;
    color: var(--n-ink);
  }

  :deep(h3) {
    margin: 22px 0 8px;
    font-size: 17px;
    font-weight: 600;
    line-height: 1.35;
    color: var(--n-ink);
  }

  :deep(> :first-child) {
    margin-top: 0;
  }
}

.brand__quote {
  display: flex;
  gap: 20px;
  align-items: center;
  justify-content: space-between;
  margin: 0 0 32px;
  padding: 20px 24px;
  border: 1px solid var(--n-line);
  border-radius: 12px;
  background: var(--n-paper);
}

.brand__quote-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
}

.brand__quote-text {
  margin: 4px 0 0;
  max-width: 60ch;
  color: var(--n-ink-2);
  font-size: 14px;
}

.brand__missing {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 16px;
}

.brand__more {
  display: flex;
  justify-content: center;
  margin-top: 32px;
}

@media (max-width: 599px) {
  .brand__quote {
    flex-direction: column;
    align-items: stretch;
    padding: 16px;
  }

  .brand__head {
    align-items: flex-start;
  }

  .brand__logo {
    width: 64px;
    height: 64px;
  }

  .brand__title {
    font-size: 26px;
  }
}
</style>
