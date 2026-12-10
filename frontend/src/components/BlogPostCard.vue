<template>
  <article class="blog-card" data-testid="blog-post-card">
    <router-link :to="blogPostPath(post.slug)" class="blog-card__link">
      <img
        v-if="post.cover"
        class="blog-card__cover"
        :src="post.cover.src"
        :srcset="post.cover.srcset ?? undefined"
        sizes="(max-width: 599px) 100vw, (max-width: 1023px) 50vw, 400px"
        :width="post.cover.width ?? undefined"
        :height="post.cover.height ?? undefined"
        alt=""
        :loading="eager ? 'eager' : 'lazy'"
      />
      <div v-else class="blog-card__cover blog-card__cover--empty" aria-hidden="true">
        <q-icon name="ph:lightbulb" size="40px" />
      </div>
      <span class="blog-card__meta">
        <span class="blog-card__kind">{{ $t(`blog.kind.${post.kind}`) }}</span>
        <time
          v-if="blogShowsDate(post.kind) && post.published_at"
          :datetime="post.published_at"
          class="blog-card__date"
          >{{ formatLongDate(post.published_at) }}</time
        >
      </span>
      <component :is="headingTag" class="blog-card__title">{{ post.title }}</component>
      <span class="blog-card__excerpt">{{ post.excerpt }}</span>
    </router-link>
  </article>
</template>

<script setup lang="ts">
import { formatLongDate } from '@app/utils';

import type { BlogPostCard } from '@/api/blog';
import { blogPostPath, blogShowsDate } from '@/utils/blog';

withDefaults(
  defineProps<{
    post: BlogPostCard;
    /** Above the fold: the cover loads at once (LCP). */
    eager?: boolean;
    /** `h2` in the list, `h3` under an article's own sections. */
    headingTag?: 'h2' | 'h3';
  }>(),
  { eager: false, headingTag: 'h2' },
);
</script>

<style scoped lang="scss">
.blog-card {
  min-width: 0;
}

.blog-card__link {
  display: flex;
  flex-direction: column;
  gap: 8px;
  height: 100%;
  color: inherit;
  text-decoration: none;
  border: 1px solid var(--n-line);
  border-radius: 12px;
  background: var(--n-paper);
  overflow: hidden;
  padding-bottom: 16px;
  transition: border-color 0.15s ease;

  &:hover,
  &:focus-visible {
    border-color: var(--n-ink-3);
  }

  &:hover .blog-card__title {
    text-decoration: underline;
  }
}

.blog-card__cover {
  display: block;
  width: 100%;
  aspect-ratio: 16 / 9;
  height: auto;
  object-fit: cover;
}

.blog-card__cover--empty {
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--n-ink-3);
  border-bottom: 1px solid var(--n-line);
}

.blog-card__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  padding: 4px 16px 0;
  font-size: 13px;
}

.blog-card__kind {
  font-weight: 600;
  color: var(--n-accent);
}

.blog-card__date {
  color: var(--n-ink-3);
}

.blog-card__title {
  margin: 0;
  padding: 0 16px;
  font-size: 18px;
  font-weight: 600;
  line-height: 1.3;
  letter-spacing: -0.01em;
}

.blog-card__excerpt {
  padding: 0 16px;
  color: var(--n-ink-2);
  font-size: 14px;
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
</style>
