<template>
  <div class="home-articles" data-testid="home-latest-articles">
    <BlogPostCard
      v-for="(post, index) in articles"
      :key="post.slug"
      :post="post"
      :eager="eager && index === 0"
      heading-tag="h3"
    />
  </div>
</template>

<script setup lang="ts">
import BlogPostCard from '@/components/BlogPostCard.vue';
import type { BlogPostCard as Card } from '@/api/blog';

/** « Derniers conseils » on the homepage (blog lot 3): the latest articles
 *  the API chose (automatic; the section is absent when none is recent). */
withDefaults(defineProps<{ articles: Card[]; eager?: boolean }>(), { eager: false });
</script>

<style scoped lang="scss">
.home-articles {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 20px;
}
</style>
