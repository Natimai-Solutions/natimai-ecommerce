<template>
  <section
    v-if="posts.length"
    class="blog-aside"
    :aria-labelledby="headingId"
    :data-testid="testid"
  >
    <h2 :id="headingId" class="blog-aside__title">{{ title }}</h2>
    <div class="blog-aside__grid">
      <BlogPostCard v-for="post in posts" :key="post.slug" :post="post" heading-tag="h3" />
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref, useId, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import BlogPostCard from '@/components/BlogPostCard.vue';
import { listBlogPosts, type BlogPostCard as Card } from '@/api/blog';
import { useShopModulesStore } from '@/stores/shopModules';

/**
 * The articles of a brand (« Nos conseils sur <marque> ») or citing a
 * product (« Guides sur ce produit »), blog lot 3. Loaded in the browser
 * only — the page's server render does not wait for them — and in the
 * visitor's language; nothing is shown when there is none, when the blog is
 * off or the call fails.
 */
const props = withDefaults(
  defineProps<{
    title: string;
    brandId?: string | null;
    productId?: string | null;
    /** Articles shown at most. */
    limit?: number;
    testid?: string;
  }>(),
  { brandId: null, productId: null, limit: 3, testid: 'blog-aside' },
);

const { locale } = useI18n();
const shopModules = useShopModulesStore();
const posts = ref<Card[]>([]);
const headingId = `blog-aside-${useId()}`;
let call = 0;

async function load(): Promise<void> {
  const current = ++call;
  const brandId = props.brandId;
  const productId = props.productId;
  if ((!brandId && !productId) || !shopModules.isOn('blog', false)) {
    posts.value = [];
    return;
  }
  try {
    const page = await listBlogPosts({
      brand_id: brandId,
      product_id: productId,
      size: props.limit,
    });
    // Only the latest call (a late answer for the previous page must not
    // fill this one).
    if (current === call) posts.value = page.items;
  } catch {
    if (current === call) posts.value = []; // the page stands without them
  }
}

onMounted(load);
watch([() => props.brandId, () => props.productId, locale], () => void load());
</script>

<style scoped lang="scss">
.blog-aside {
  margin: 32px 0;
}

.blog-aside__title {
  margin: 0 0 16px;
  font-size: 22px;
  font-weight: 600;
  letter-spacing: -0.01em;
}

.blog-aside__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 20px;
}
</style>
