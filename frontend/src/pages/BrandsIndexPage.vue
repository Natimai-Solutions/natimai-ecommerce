<template>
  <q-page class="brands page-container">
    <header class="brands__head">
      <h1 class="brands__title">{{ $t('brand_index.title') }}</h1>
      <p class="brands__lead">{{ $t('brand_index.lead', { shop: shopName }) }}</p>
    </header>

    <div v-if="store.loading && !store.brands.length" class="brands__grid" aria-busy="true">
      <q-skeleton v-for="n in 8" :key="n" type="rect" height="132px" />
    </div>

    <div v-else-if="store.error" class="brands__missing">
      <p class="brands__empty">{{ $t('brand_index.load_failed') }}</p>
      <q-btn
        unelevated
        no-caps
        color="primary"
        :label="$t('brand.see_catalogue')"
        to="/catalogue"
      />
    </div>

    <div v-else-if="!store.brands.length" class="brands__missing" data-testid="brands-empty">
      <p class="brands__empty">{{ $t('brand_index.empty') }}</p>
      <q-btn
        unelevated
        no-caps
        color="primary"
        :label="$t('brand.see_catalogue')"
        to="/catalogue"
      />
    </div>

    <template v-else>
      <nav v-if="groups.length > 1" class="brands__letters" :aria-label="$t('brand_index.letters')">
        <a
          v-for="group in groups"
          :key="group.letter"
          :href="`#marques-${letterId(group.letter)}`"
          >{{ group.letter }}</a
        >
      </nav>

      <section
        v-for="group in groups"
        :id="`marques-${letterId(group.letter)}`"
        :key="group.letter"
        class="brands__group"
        :aria-labelledby="`marques-${letterId(group.letter)}-title`"
      >
        <h2 :id="`marques-${letterId(group.letter)}-title`" class="brands__letter">
          {{ group.letter }}
        </h2>
        <ul class="brands__grid" data-testid="brands-list">
          <li v-for="brand in group.brands" :key="brand.id">
            <router-link :to="`/marque/${brand.slug}`" class="brand-tile">
              <span class="brand-tile__mark" :class="{ 'brand-tile__mark--logo': brand.logo }">
                <img
                  v-if="brand.logo"
                  :src="brand.logo.src"
                  :srcset="brand.logo.srcset ?? undefined"
                  sizes="160px"
                  :width="brand.logo.width ?? undefined"
                  :height="brand.logo.height ?? undefined"
                  alt=""
                  loading="lazy"
                />
                <span v-else class="brand-tile__initial" aria-hidden="true">{{
                  brand.name.charAt(0)
                }}</span>
              </span>
              <span class="brand-tile__name">{{ brand.name }}</span>
              <span class="brand-tile__count text-subtle">{{
                $t('brand.count', { n: brand.product_count }, brand.product_count ?? 0)
              }}</span>
            </router-link>
          </li>
        </ul>
      </section>
    </template>
  </q-page>
</template>

<script lang="ts">
import { defineComponent } from 'vue';

// Server render: the list is loaded before setup, so that the page arrives
// complete for search engines (like the brand page).
export default defineComponent({
  async preFetch({ store }) {
    if (!import.meta.env.QUASAR_SERVER) return;
    const [{ useBrandIndexStore }, { currentRequestScope }] = await Promise.all([
      import('@/stores/brandIndex'),
      import('@/ssr/requestScope'),
    ]);
    await useBrandIndexStore(store).load(currentRequestScope()?.locale ?? 'fr');
  },
});
</script>

<script setup lang="ts">
import { computed, onMounted, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { usePageLocale, usePageMeta } from '@/composables/usePageMeta';
import { useShopPlace } from '@/composables/useShopPlace';
import { localText } from '@/utils/localSeo';
import { useBrandIndexStore } from '@/stores/brandIndex';
import { useShopModulesStore } from '@/stores/shopModules';
import { groupBrandsByLetter } from '@/utils/brands';
import { breadcrumbList, jsonLd } from '@/utils/seo';

const { t, locale } = useI18n();
const store = useBrandIndexStore();
const shopModules = useShopModulesStore();

const shopName = computed(() => shopModules.config.shop_name || 'Natimai');
const place = useShopPlace();
const groups = computed(() => groupBrandsByLetter(store.brands));

/** `#` is no valid fragment: the anchor of the « other » group. */
function letterId(letter: string): string {
  return letter === '#' ? 'autres' : letter.toLowerCase();
}

const pageLang = usePageLocale();
usePageMeta(() => {
  const breadcrumb = breadcrumbList(
    [
      { name: t('layout.home'), path: '/' },
      { name: t('brand_index.title'), path: '/marques' },
    ],
    pageLang.value,
  );
  return {
    title: t('brand_index.meta_title', { shop: shopName.value }),
    description: localText(t, 'brand_index.meta_description', place.value, {
      shop: shopName.value,
    }),
    noindex: store.error !== null,
    script: breadcrumb ? { ldBreadcrumb: jsonLd(breadcrumb) } : {},
  };
});

onMounted(() => store.load(locale.value));
watch(locale, (value) => void store.load(value));
</script>

<style scoped lang="scss">
.brands {
  padding-top: 24px;
  padding-bottom: 48px;
}

.brands__head {
  margin-bottom: 20px;
}

.brands__title {
  margin: 0;
  font-size: 32px;
  font-weight: 600;
  line-height: 1.15;
  letter-spacing: -0.025em;
}

.brands__lead {
  margin: 8px 0 0;
  max-width: 70ch;
  color: var(--n-ink-2);
}

.brands__letters {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-bottom: 24px;

  a {
    min-width: 32px;
    padding: 4px 8px;
    border: 1px solid var(--n-line);
    border-radius: var(--n-radius);
    color: var(--n-ink-2);
    font-weight: 600;
    text-align: center;
    text-decoration: none;

    &:hover {
      border-color: var(--n-ink-3);
      color: var(--n-ink);
    }
  }
}

.brands__group {
  margin-bottom: 28px;
  scroll-margin-top: 96px;
}

.brands__letter {
  margin: 0 0 12px;
  font-size: 20px;
  font-weight: 600;
}

.brands__grid {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 16px;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
}

.brand-tile {
  display: flex;
  flex-direction: column;
  gap: 6px;
  height: 100%;
  padding: 12px;
  border: 1px solid var(--n-line);
  border-radius: var(--n-radius-lg);
  background: var(--n-surface);
  color: var(--n-ink);
  text-decoration: none;

  &:hover {
    border-color: var(--n-line-2);
  }
}

.brand-tile__mark {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 72px;
  padding: 8px;
  border-radius: var(--n-radius);
  background: var(--n-tile);

  img {
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
  }
}

// Logos are drawn for a light background: a light well in both themes.
.brand-tile__mark--logo {
  background: var(--n-paper);
}

.brand-tile__initial {
  color: var(--n-ink-3);
  font-size: 28px;
  font-weight: 600;
}

.brand-tile__name {
  font-weight: 600;
  overflow-wrap: anywhere;
}

.brand-tile__count {
  font-size: 13px;
}

.brands__empty {
  color: var(--n-ink-2);
}

.brands__missing {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 16px;
}

@media (max-width: 599px) {
  .brands__grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px;
  }

  .brands__title {
    font-size: 26px;
  }
}
</style>
