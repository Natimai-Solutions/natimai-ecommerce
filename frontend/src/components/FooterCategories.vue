<template>
  <!-- The shop's main categories, on every page: links search engines
       follow to the category pages from anywhere on the site. -->
  <nav
    v-if="categories.length > 0"
    class="footer-categories page-container"
    :aria-label="$t('layout.footer_categories')"
    data-testid="footer-categories"
  >
    <router-link
      v-for="category in categories"
      :key="category.id"
      :to="categoryHref(category.id, pageLang)"
    >
      {{ category.title ?? category.name }}
    </router-link>
  </nav>
</template>

<script setup lang="ts">
import { computed, onMounted, onServerPrefetch } from 'vue';

import { usePageLocale } from '@/composables/usePageMeta';
import { useCategoryPagesStore } from '@/stores/categoryPages';
import { useProductsStore } from '@/stores/products';
import { categoryHref, footerCategories } from '@/utils/catalogueLinks';

const products = useProductsStore();
const categoryPages = useCategoryPagesStore();
const pageLang = usePageLocale();

const categories = computed(() =>
  footerCategories(products.categories, categoryPages.withProducts, pageLang.value),
);

// Part of the server render (the links are in the HTML); the browser reuses
// what the server loaded.
async function load(): Promise<void> {
  await Promise.all([products.loadCategories(), categoryPages.load()]);
}
onServerPrefetch(load);
onMounted(() => void load());
</script>

<style scoped lang="scss">
.footer-categories {
  padding-bottom: 28px;
  display: flex;
  flex-wrap: wrap;
  gap: 8px 24px;
  font-size: 13px;

  a {
    color: inherit;
    text-decoration: none;
    transition: color 0.2s ease;

    &:hover {
      color: var(--n-accent);
    }
  }
}
</style>
