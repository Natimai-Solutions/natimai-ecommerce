<template>
  <q-page class="post page-container">
    <AppNotice
      v-if="previewExpired || (store.preview && store.post)"
      :tone="previewExpired ? 'error' : 'warning'"
      dense
      class="q-mb-md"
      data-testid="blog-preview-notice"
    >
      {{
        previewExpired
          ? $t('blog.preview_failed')
          : $t('blog.preview_notice', {
              state: $t(`blog.state.${store.post?.preview_state ?? 'draft'}`),
            })
      }}
    </AppNotice>

    <div v-if="store.loading && !store.post" class="post__loading" aria-busy="true">
      <q-skeleton type="text" width="20%" />
      <q-skeleton type="text" width="70%" height="44px" />
      <q-skeleton type="rect" height="320px" />
    </div>

    <div v-else-if="store.error" class="post__missing">
      <h1 class="post__title">
        {{ isMissing ? $t('blog.post_not_found') : $t('blog.post_load_failed') }}
      </h1>
      <q-btn unelevated no-caps color="primary" :label="$t('blog.see_all')" :to="BLOG_PATH" />
    </div>

    <article v-else-if="post" class="post__article">
      <nav class="post__crumbs text-subtle" :aria-label="$t('pack.breadcrumb')">
        <router-link to="/">{{ $t('layout.home') }}</router-link>
        <span aria-hidden="true"> / </span>
        <router-link :to="BLOG_PATH">{{ $t('blog.title') }}</router-link>
        <span aria-hidden="true"> / </span>
        <router-link :to="{ path: BLOG_PATH, query: blogListQuery(post.kind, 1) }">{{
          $t(`blog.kind_plural.${post.kind}`)
        }}</router-link>
      </nav>

      <header class="post__head">
        <p class="post__kind">{{ $t(`blog.kind.${post.kind}`) }}</p>
        <h1 class="post__title">{{ post.title }}</h1>
        <p v-if="post.excerpt" class="post__excerpt">{{ post.excerpt }}</p>
        <p class="post__byline text-subtle" data-testid="blog-byline">
          <span>{{ $t('blog.author', { shop: shopName }) }}</span>
          <template v-if="blogShowsDate(post.kind) && post.published_at">
            <span aria-hidden="true"> · </span>
            <time :datetime="post.published_at" data-testid="blog-date">{{
              formatLongDate(post.published_at)
            }}</time>
          </template>
        </p>
      </header>

      <img
        v-if="post.cover"
        class="post__cover"
        :src="post.cover.src"
        :srcset="post.cover.srcset ?? undefined"
        sizes="(max-width: 879px) 100vw, 880px"
        :width="post.cover.width ?? undefined"
        :height="post.cover.height ?? undefined"
        alt=""
        fetchpriority="high"
      />

      <AppNotice
        v-if="frenchOnly"
        tone="info"
        icon="ph:translate"
        class="q-mb-md"
        data-testid="blog-french-only"
      >
        {{ $t('blog.french_only') }}
      </AppNotice>

      <!-- eslint-disable-next-line vue/no-v-html -- sanitised by DOMPurify -->
      <div class="prose post__body" data-testid="blog-body" v-html="safeHtml"></div>

      <CartErrorToast v-model="cartError" />

      <section
        v-if="cited.length"
        class="post__section"
        aria-labelledby="post-products-title"
        data-testid="blog-products"
      >
        <h2 id="post-products-title" class="post__section-title">
          {{ $t('blog.products_title') }}
        </h2>
        <div class="post__products">
          <div v-for="item in cited" :key="item.product.id" class="cited">
            <p v-if="item.label" class="cited__label">{{ item.label }}</p>
            <ProductCard
              :product="item.product"
              @add-to-cart="onAddToCart"
              @compare-full="cartError = t('compare.full', { max: COMPARE_MAX })"
            />
          </div>
        </div>
      </section>

      <section
        v-if="packs.length"
        class="post__section"
        aria-labelledby="post-packs-title"
        data-testid="blog-packs"
      >
        <h2 id="post-packs-title" class="post__section-title">{{ $t('blog.packs_title') }}</h2>
        <div class="post__packs">
          <PackCard v-for="item in packs" :key="item.id" :pack="item" />
        </div>
      </section>

      <div v-if="post.brand || post.category" class="post__links" data-testid="blog-links">
        <q-btn
          v-if="post.brand"
          outline
          no-caps
          color="primary"
          icon="ph:storefront"
          :label="$t('blog.see_brand', { name: post.brand.name })"
          :to="{ name: 'brand', params: { slug: post.brand.slug } }"
        />
        <q-btn
          v-if="post.category"
          outline
          no-caps
          color="primary"
          icon="ph:squares-four"
          :label="$t('blog.see_category', { name: post.category.name })"
          :to="{ path: '/catalogue', query: { cat: post.category.id } }"
        />
      </div>

      <section
        v-if="showsQuote"
        class="post__quote"
        aria-labelledby="post-quote-title"
        data-testid="blog-quote"
      >
        <div class="post__quote-text">
          <h2 id="post-quote-title" class="post__quote-title">{{ $t('blog.quote_title') }}</h2>
          <p class="post__quote-lead">
            {{ cited.length ? $t('blog.quote_lead_products') : $t('blog.quote_lead') }}
          </p>
        </div>
        <q-btn
          unelevated
          no-caps
          color="primary"
          icon="ph:file-text"
          :label="$t('blog.quote_button')"
          data-testid="blog-request-quote"
          @click="quoteDialog = true"
        />
      </section>

      <QuoteRequestDialog
        v-if="showsQuote"
        v-model="quoteDialog"
        :context="{ type: 'article', id: post.id, name: post.title }"
        :items="quoteItems"
      />

      <section
        v-if="post.related.length"
        class="post__section post__related"
        aria-labelledby="post-related-title"
        data-testid="blog-related"
      >
        <h2 id="post-related-title" class="post__section-title">
          {{ $t('blog.related_title') }}
        </h2>
        <div class="post__related-grid">
          <BlogPostCard
            v-for="item in post.related"
            :key="item.slug"
            :post="item"
            heading-tag="h3"
          />
        </div>
      </section>
    </article>
  </q-page>
</template>

<script lang="ts">
import { defineComponent } from 'vue';

// Server render: the article is loaded before setup, so that the title,
// description and JSON-LD are its own. A preview never renders on the
// server: its token is in the fragment, which the browser does not send.
export default defineComponent({
  async preFetch({ store, currentRoute }) {
    if (!import.meta.env.QUASAR_SERVER) return;
    const slug = currentRoute.params['slug'];
    if (typeof slug !== 'string') return;
    const [{ useBlogPostStore }, { currentRequestScope, markNotFoundIf }] = await Promise.all([
      import('@/stores/blogPost'),
      import('@/ssr/requestScope'),
    ]);
    const page = useBlogPostStore(store);
    await page.load(slug, currentRequestScope()?.locale ?? 'fr');
    // Missing, unpublished or scheduled: the server answers 404, not 200.
    markNotFoundIf(page.error);
  },
});
</script>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import DOMPurify from 'isomorphic-dompurify';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import type { components } from '@app/api-types';
import AppNotice from '@app/ui/AppNotice.vue';
import { formatLongDate } from '@app/utils';

import BlogPostCard from '@/components/BlogPostCard.vue';
import CartErrorToast from '@/components/CartErrorToast.vue';
import PackCard from '@/components/PackCard.vue';
import ProductCard from '@/components/ProductCard.vue';
import QuoteRequestDialog from '@/components/QuoteRequestDialog.vue';
import { trackBlogPostView } from '@/api/blog';
import { listPacks, type PackSummary } from '@/api/packs';
import { getProductsByIds } from '@/api/products';
import { usePageLocale, usePageMeta } from '@/composables/usePageMeta';
import { useAuthStore } from '@/stores/auth';
import { useBlogPostStore } from '@/stores/blogPost';
import { useCartStore } from '@/stores/cart';
import { COMPARE_MAX } from '@/stores/compare';
import { useShopModulesStore } from '@/stores/shopModules';
import { useUiStore } from '@/stores/ui';
import {
  BLOG_PATH,
  blogListQuery,
  blogFeedLink,
  blogPostingLd,
  blogPostPath,
  blogPreviewTokenFromHash,
  blogSeoDescription,
  blogSeoTitle,
  blogQuoteItems,
  blogShowsDate,
  blogShowsQuote,
  citedProducts,
} from '@/utils/blog';
import { breadcrumbList, jsonLd, localizedUrl, publicSiteUrl } from '@/utils/seo';

type ProductPublic = components['schemas']['ProductPublic'];

const { t, locale } = useI18n();
const route = useRoute();
const router = useRouter();
const store = useBlogPostStore();
const authStore = useAuthStore();
const cartStore = useCartStore();
const uiStore = useUiStore();
const shopModules = useShopModulesStore();
const cartError = ref<string | null>(null);

const post = computed(() => store.post);
const slug = computed(() => (typeof route.params.slug === 'string' ? route.params.slug : ''));
const shopName = computed(() => shopModules.config.shop_name || 'Natimai');
const isMissing = computed(() => store.error === 'not_found' || store.error === 'preview');
/** Served in the shop's default language although the interface is in another one. */
const frenchOnly = computed(() => !!post.value && post.value.lang !== locale.value);

/** Written in the back-office (cleaned by nh3 when saved), never shown
 *  unclean (server render included). */
const safeHtml = computed(() => (post.value ? DOMPurify.sanitize(post.value.body_html) : ''));

// ------------------------------------------------------------ preview

const PREVIEW_KEY = 'blog-preview';

/** The preview token of this tab, for the article it was issued for (a reload
 *  keeps the preview; another article shows its public page). */
function rememberPreview(value: { slug: string; token: string } | null): void {
  try {
    if (value) window.sessionStorage.setItem(PREVIEW_KEY, JSON.stringify(value));
    else window.sessionStorage.removeItem(PREVIEW_KEY);
  } catch {
    // Blocked storage: a reload simply shows the public page.
  }
}
function rememberedToken(forSlug: string): string | null {
  try {
    const raw = window.sessionStorage.getItem(PREVIEW_KEY);
    const value = raw ? (JSON.parse(raw) as { slug?: string; token?: string }) : null;
    return value?.slug === forSlug && value.token ? value.token : null;
  } catch {
    return null;
  }
}

/** The preview link expired: said above the public article (or above
 *  « not found » when there is no public version). */
const previewExpired = ref(false);

/** `token`: the one the preview link just brought, read from the address
 *  (storage only keeps it for a reload, and may be blocked). */
async function load(token: string | null = rememberedToken(slug.value)): Promise<void> {
  previewExpired.value = false;
  if (token) {
    await store.loadPreview(slug.value, token, locale.value);
    if (store.error !== 'preview') return;
    // Expired: the public article (if any) rather than « not found ».
    rememberPreview(null);
    previewExpired.value = true;
  }
  await store.load(slug.value, locale.value);
  countView();
}

/** The article counted for this page (lot 3): once per article shown, in
 *  the browser only (`load` runs there from `onMounted` and the watchers),
 *  never for a draft's preview. */
let counted: string | null = null;
function countView(): void {
  const id = post.value?.id;
  if (!import.meta.env.QUASAR_CLIENT || !id || store.preview || counted === id) return;
  counted = id;
  void trackBlogPostView(id);
}

// ---------------------------------------------- products and configurations

/** The products cited, at the visitor's prices (loaded in the browser: the
 *  server render is anonymous); hidden products are left out by the API. */
const products = ref<ProductPublic[]>([]);
const packs = ref<PackSummary[]>([]);
const cited = computed(() => citedProducts(post.value?.products ?? [], products.value));
let commerceCall = 0;

async function loadCommerce(): Promise<void> {
  const call = ++commerceCall;
  const current = post.value;
  if (!current) {
    products.value = [];
    packs.value = [];
    return;
  }
  const ids = current.products.map((item) => item.product_id);
  const [foundProducts, foundPacks] = await Promise.all([
    ids.length ? getProductsByIds(ids).catch(() => []) : Promise.resolve([]),
    current.pack_ids.length
      ? listPacks({ ids: current.pack_ids, limit: current.pack_ids.length }).catch(() => [])
      : Promise.resolve([]),
  ]);
  // Only the latest call for the article still shown.
  if (call !== commerceCall || post.value?.id !== current.id) return;
  products.value = foundProducts;
  packs.value = foundPacks;
}

// ---------------------------------------------------------------- quote

/** « A question about this? » (lot 2): hidden without the quotes module,
 *  when the article turns it off, and in a draft's preview. */
const showsQuote = computed(() => blogShowsQuote(post.value, shopModules.isOn('quotes')));
const quoteDialog = ref(false);
/** Pre-filled with the products cited (the reader may change or remove them). */
const quoteItems = computed(() => blogQuoteItems(cited.value));

async function onAddToCart(product: ProductPublic) {
  cartError.value = null;
  const ok = await cartStore.addItem(product.id, 1, product);
  if (ok) {
    uiStore.openCartDrawer(product.id);
    return;
  }
  cartError.value = cartStore.error ?? t('catalogue.add_failed');
}

// ------------------------------------------------------------------ SEO

const pageLang = usePageLocale();
usePageMeta(() => {
  const current = post.value;
  if (!current) {
    return { title: `${t('blog.post_not_found')} | ${shopName.value}`, noindex: true };
  }
  const path = blogPostPath(current.slug);
  const url = localizedUrl(path, pageLang.value);
  const breadcrumb = breadcrumbList(
    [
      { name: t('layout.home'), path: '/' },
      { name: t('blog.title'), path: BLOG_PATH },
      { name: current.title, path },
    ],
    pageLang.value,
  );
  const script: Record<string, Record<string, string>> = {};
  if (url && !store.preview) {
    script['ldArticle'] = jsonLd(
      blogPostingLd(current, {
        url,
        siteUrl: publicSiteUrl(),
        shopName: shopName.value,
        logo: shopModules.config.branding?.logo?.src ?? null,
      }),
    );
  }
  if (breadcrumb && !store.preview) script['ldBreadcrumb'] = jsonLd(breadcrumb);
  return {
    title: t('blog.meta_post_title', { title: blogSeoTitle(current), shop: shopName.value }),
    ogTitle: blogSeoTitle(current),
    description: blogSeoDescription(current),
    type: 'article',
    image: current.cover?.src ?? null,
    publishedTime: current.published_at ?? null,
    modifiedTime: current.modify_at ?? null,
    canonicalPath: path,
    feed: blogFeedLink(t('blog.rss_title', { shop: shopName.value })),
    // A preview is never indexed (the API says so too).
    noindex: store.preview,
    script,
  };
});

onMounted(async () => {
  // The admin's preview link (#apercu=…): the token leaves the address at
  // once (not in the history, nor in an error report), through the router so
  // that its own state forgets it too; it is kept for this tab, for a reload.
  const token = blogPreviewTokenFromHash(window.location.hash);
  if (token) {
    rememberPreview({ slug: slug.value, token });
    await router.replace({ path: route.path, query: route.query, hash: '' });
  }
  await load(token ?? rememberedToken(slug.value));
  await loadCommerce();
});
watch([slug, locale], () => void load());
// Names follow the language, prices the customer (signing in or out, or into
// another account without signing out).
watch([() => post.value?.id, locale, () => authStore.identity], () => void loadCommerce());
</script>

<style scoped lang="scss">
.post {
  padding-top: 24px;
  padding-bottom: 48px;
}

.post__article {
  max-width: 880px;
  margin: 0 auto;
}

.post__crumbs {
  margin-bottom: 16px;
  font-size: 14px;

  a {
    color: inherit;
  }
}

.post__head {
  margin-bottom: 20px;
}

.post__kind {
  margin: 0 0 6px;
  color: var(--n-accent);
  font-size: 14px;
  font-weight: 600;
}

.post__title {
  margin: 0;
  font-size: 36px;
  font-weight: 600;
  line-height: 1.15;
  letter-spacing: -0.025em;
}

.post__excerpt {
  margin: 12px 0 0;
  color: var(--n-ink-2);
  font-size: 18px;
  line-height: 1.5;
}

.post__byline {
  margin: 12px 0 0;
  font-size: 14px;
}

.post__cover {
  display: block;
  width: 100%;
  height: auto;
  aspect-ratio: 16 / 9;
  object-fit: cover;
  border-radius: 12px;
  margin-bottom: 24px;
}

.post__body {
  // Aligned with the title, not centred as a `.prose` page.
  margin: 0 0 40px;
}

.post__section {
  margin-bottom: 40px;
}

.post__section-title {
  margin: 0 0 16px;
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.01em;
}

.post__products {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 20px;
}

.cited {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.cited__label {
  align-self: flex-start;
  margin: 0;
  padding: 2px 10px;
  border-radius: var(--n-radius-pill);
  background: var(--n-paper);
  border: 1px solid var(--n-line);
  font-size: 13px;
  font-weight: 600;
}

.post__packs {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 20px;
}

.post__links {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 40px;
}

.post__quote {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 16px 24px;
  margin-bottom: 40px;
  padding: 24px;
  border-radius: 12px;
  background: var(--n-paper);
  border: 1px solid var(--n-line);
}

.post__quote-text {
  flex: 1 1 320px;
  min-width: 0;
}

.post__quote-title {
  margin: 0;
  font-size: 20px;
  font-weight: 600;
  letter-spacing: -0.01em;
}

.post__quote-lead {
  margin: 6px 0 0;
  color: var(--n-ink-2);
}

.post__related-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 20px;
}

.post__missing {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 16px;
}

@media (max-width: 599px) {
  .post__title {
    font-size: 28px;
  }

  .post__excerpt {
    font-size: 16px;
  }
}
</style>
