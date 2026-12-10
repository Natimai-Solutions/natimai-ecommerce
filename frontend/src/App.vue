<template>
  <router-view />
</template>

<script setup lang="ts">
import { onMounted } from 'vue';
import { useMeta } from 'quasar';
import { useI18n } from 'vue-i18n';
import { useShopModulesStore } from '@/stores/shopModules';
import { useSiteOpenGraph } from '@/composables/usePageMeta';
import { useShopPlace } from '@/composables/useShopPlace';
import { localText } from '@/utils/localSeo';
import { siteIconPath } from '@/utils/siteIcon';

// <html lang> follows the interface language, server render included.
const { locale, t } = useI18n({ useScope: 'global' });
// The site icon chosen in the back-office (R9 / T9) replaces the bundled
// favicons. Only one set of <link rel="icon"> exists at a time: index.html
// declares none, so the browser cannot pick a bundled icon over the chosen one.
const shop = useShopModulesStore();
const siteOpenGraph = useSiteOpenGraph();
const place = useShopPlace();
useMeta(() => {
  const icon = shop.config.branding?.icon;
  const link: Record<string, Record<string, string>> = {};
  if (icon) {
    // Served from this origin (the SSR server relays the API's PNGs): the
    // home page and its icon on one host for search engines. 48, 96 and 192
    // are the sizes Google shows in its results (multiples of 48 px).
    for (const size of [16, 32, 48, 96, 192].filter((s) => icon.sizes.includes(s))) {
      link[`icon${size}`] = {
        rel: 'icon',
        type: 'image/png',
        sizes: `${size}x${size}`,
        href: siteIconPath(icon.base, size),
      };
    }
    if (icon.sizes.includes(180)) {
      link['apple'] = {
        rel: 'apple-touch-icon',
        sizes: '180x180',
        href: siteIconPath(icon.base, 180),
      };
    }
    link['manifest'] = { rel: 'manifest', href: icon.manifest };
  } else {
    // Nothing chosen yet: the bundled icons, with absolute paths so nested
    // routes (/produit/…) resolve them too.
    for (const size of [16, 32, 96, 128]) {
      link[`icon${size}`] = {
        rel: 'icon',
        type: 'image/png',
        sizes: `${size}x${size}`,
        href: `/icons/favicon-${size}x${size}.png`,
      };
    }
  }
  // Defaults for any page that sets none; a page's own title and
  // description (same `description` key) replace them.
  return {
    title: shop.config.shop_name || 'Natimai',
    meta: {
      description: {
        name: 'description',
        content: localText(t, 'home.meta_description', place.value),
      },
      // Every page, those calling `useMeta` themselves included.
      ...siteOpenGraph(),
    },
    htmlAttr: { lang: locale.value },
    link,
  };
});

// Marks the end of hydration: inputs filled before it are reset by Vue, so the
// e2e suite waits for this before interacting with the page.
onMounted(() => {
  document.documentElement.dataset.hydrated = 'true';
});
</script>
