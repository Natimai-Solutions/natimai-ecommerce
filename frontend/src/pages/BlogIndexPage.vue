<template>
  <q-page class="blog page-container">
    <header class="blog__head">
      <h1 class="blog__title">{{ $t('blog.title') }}</h1>
      <p class="blog__lead">{{ $t('blog.lead', { shop: shopName }) }}</p>
    </header>

    <nav class="blog__kinds" :aria-label="$t('blog.kinds_label')" data-testid="blog-kinds">
      <router-link
        :to="{ path: BLOG_PATH }"
        class="blog__kind"
        :class="{ 'blog__kind--active': kind === null }"
        :aria-current="kind === null ? 'page' : undefined"
        >{{ $t('blog.all_kinds') }}</router-link
      >
      <router-link
        v-for="option in BLOG_KINDS"
        :key="option"
        :to="{ path: BLOG_PATH, query: blogListQuery(option, 1) }"
        class="blog__kind"
        :class="{ 'blog__kind--active': kind === option }"
        :aria-current="kind === option ? 'page' : undefined"
        >{{ $t(`blog.kind_plural.${option}`) }}</router-link
      >
    </nav>

    <div v-if="store.loading && !store.posts.length" class="blog__grid" aria-busy="true">
      <div v-for="n in 6" :key="n">
        <q-skeleton type="rect" height="180px" />
        <q-skeleton type="text" width="40%" />
        <q-skeleton type="text" width="80%" height="28px" />
      </div>
    </div>

    <div v-else-if="store.error" class="blog__missing">
      <p class="blog__empty">
        {{
          store.error === 'page_not_found'
            ? $t('blog.page_not_found')
            : store.error === 'not_found'
              ? $t('blog.not_found')
              : $t('blog.load_failed')
        }}
      </p>
      <q-btn
        v-if="store.error === 'page_not_found'"
        unelevated
        no-caps
        color="primary"
        :label="$t('blog.see_all')"
        :to="BLOG_PATH"
      />
      <q-btn
        v-else
        unelevated
        no-caps
        color="primary"
        :label="$t('brand.see_catalogue')"
        to="/catalogue"
      />
    </div>

    <p v-else-if="!store.posts.length" class="blog__empty" data-testid="blog-empty">
      {{ kind ? $t('blog.empty_kind') : $t('blog.empty') }}
    </p>

    <template v-else>
      <div class="blog__grid" data-testid="blog-list">
        <BlogPostCard
          v-for="(post, index) in store.posts"
          :key="post.slug"
          :post="post"
          :eager="index < 3 && page === 1"
        />
      </div>

      <nav v-if="pageCount > 1" class="blog__pagination" :aria-label="$t('blog.pagination')">
        <span class="font-mono text-subtle">{{
          $t('catalogue.page_of', { page, total: pageCount })
        }}</span>
        <q-pagination
          :model-value="page"
          :max="pageCount"
          :max-pages="5"
          boundary-numbers
          direction-links
          flat
          color="secondary"
          active-design="unelevated"
          active-color="primary"
          active-text-color="white"
          class="font-mono"
          :to-fn="pageLink"
        />
      </nav>
    </template>
  </q-page>
</template>

<script lang="ts">
import { defineComponent } from 'vue';

// Server render: the list is loaded before setup, so that the page arrives
// complete (and its title is computed once with it).
export default defineComponent({
  async preFetch({ store, currentRoute }) {
    if (!import.meta.env.QUASAR_SERVER) return;
    const [{ useBlogIndexStore }, { currentRequestScope, markNotFoundIf }, helpers] =
      await Promise.all([
        import('@/stores/blogIndex'),
        import('@/ssr/requestScope'),
        import('@/utils/blog'),
      ]);
    const list = useBlogIndexStore(store);
    await list.load(
      helpers.blogKindFromQuery(currentRoute.query),
      helpers.blogPageFromQuery(currentRoute.query),
      currentRequestScope()?.locale ?? 'fr',
    );
    // Module switched off, or a page past the last one: the server answers
    // 404, not 200.
    markNotFoundIf(list.error === 'page_not_found' ? 'not_found' : list.error);
  },
});
</script>

<script setup lang="ts">
import { computed, onMounted, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute } from 'vue-router';

import BlogPostCard from '@/components/BlogPostCard.vue';
import { usePageLocale, usePageMeta } from '@/composables/usePageMeta';
import { useBlogIndexStore } from '@/stores/blogIndex';
import { useShopModulesStore } from '@/stores/shopModules';
import {
  BLOG_KINDS,
  BLOG_PAGE_SIZE,
  BLOG_PATH,
  blogFeedLink,
  blogKindFromQuery,
  blogListPath,
  blogListQuery,
  blogPageCount,
  blogPageFromQuery,
} from '@/utils/blog';
import { breadcrumbList, jsonLd } from '@/utils/seo';

const { t, locale } = useI18n();
const route = useRoute();
const store = useBlogIndexStore();
const shopModules = useShopModulesStore();

const shopName = computed(() => shopModules.config.shop_name || 'Natimai');
const kind = computed(() => blogKindFromQuery(route.query));
const page = computed(() => blogPageFromQuery(route.query));
const pageCount = computed(() => blogPageCount(store.total, BLOG_PAGE_SIZE));

function pageLink(target: number) {
  return { path: BLOG_PATH, query: blogListQuery(kind.value, target) };
}

async function load() {
  await store.load(kind.value, page.value, locale.value);
}

const pageLang = usePageLocale();
usePageMeta(() => {
  const section = kind.value ? t(`blog.kind_plural.${kind.value}`) : null;
  const title = section
    ? t('blog.meta_title_kind', { kind: section, shop: shopName.value })
    : t('blog.meta_title', { shop: shopName.value });
  const breadcrumb = breadcrumbList(
    [
      { name: t('layout.home'), path: '/' },
      { name: t('blog.title'), path: BLOG_PATH },
    ],
    pageLang.value,
  );
  return {
    title,
    description: t('blog.meta_description', { shop: shopName.value }),
    // Pages from the second: not indexed, their articles still followed;
    // a missing list (module off) is not indexed at all.
    noindex: page.value > 1 || store.error !== null,
    follow: page.value > 1 && store.error === null,
    canonicalPath: blogListPath(kind.value, page.value),
    feed: blogFeedLink(t('blog.rss_title', { shop: shopName.value })),
    script: breadcrumb && !kind.value ? { ldBreadcrumb: jsonLd(breadcrumb) } : {},
  };
});

onMounted(load);
watch([kind, page, locale], load);
</script>

<style scoped lang="scss">
.blog {
  padding-top: 24px;
  padding-bottom: 48px;
}

.blog__head {
  margin-bottom: 20px;
}

.blog__title {
  margin: 0;
  font-size: 32px;
  font-weight: 600;
  line-height: 1.15;
  letter-spacing: -0.025em;
}

.blog__lead {
  margin: 8px 0 0;
  max-width: 70ch;
  color: var(--n-ink-2);
}

.blog__kinds {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 24px;
}

.blog__kind {
  padding: 6px 14px;
  border: 1px solid var(--n-line);
  border-radius: var(--n-radius-pill);
  color: var(--n-ink-2);
  font-size: 14px;
  text-decoration: none;

  &:hover {
    border-color: var(--n-ink-3);
    color: var(--n-ink);
  }
}

.blog__kind--active {
  background: var(--n-ink);
  border-color: var(--n-ink);
  color: var(--n-on-ink);

  &:hover {
    color: var(--n-on-ink);
  }
}

.blog__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 24px;
}

.blog__empty {
  color: var(--n-ink-2);
}

.blog__missing {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 16px;
}

.blog__pagination {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 12px;
  margin-top: 32px;
}

@media (max-width: 599px) {
  .blog__title {
    font-size: 26px;
  }
}
</style>
