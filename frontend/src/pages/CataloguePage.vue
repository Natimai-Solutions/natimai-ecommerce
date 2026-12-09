<template>
  <q-page class="catalogue page-container">
    <!-- Catégories -->
    <nav
      v-if="categoryOptions.length > 0"
      class="catalogue__cats"
      :aria-label="$t('catalogue.categories')"
    >
      <!-- Real links to each category page (search engines follow them); a
           plain click filters in place, as before. -->
      <router-link v-slot="{ href }" :to="categoryHref(null, pageLang)" custom>
        <a
          :href="href"
          class="chip"
          :class="{ 'chip--active': selectedCategory === null }"
          :aria-current="selectedCategory === null ? 'true' : undefined"
          @click="onCategoryLink($event, null)"
        >
          {{ $t('catalogue.all') }}
        </a>
      </router-link>
      <!-- Niveaux : « Réseau › WiFi » puis les rayons de ce niveau. Un parent
           choisi liste aussi les produits de ses sous-catégories. -->
      <router-link
        v-for="crumb in categoryCrumbs"
        :key="crumb.id"
        v-slot="{ href }"
        :to="categoryHref(crumb.id, pageLang)"
        custom
      >
        <!-- The category shown, when it has sub-categories: selected, not a
             way back (its link is this page). -->
        <a
          v-if="crumb.current"
          :href="href"
          class="chip chip--active"
          aria-current="true"
          data-testid="catalogue-current-category"
          @click="onCategoryLink($event, crumb.id)"
        >
          {{ crumb.label }}
        </a>
        <a
          v-else
          :href="href"
          class="chip chip--parent"
          :aria-label="$t('catalogue.back_to', { name: crumb.label })"
          @click="onCategoryLink($event, crumb.id)"
        >
          <q-icon name="ph:caret-left" size="12px" />
          {{ crumb.label }}
        </a>
      </router-link>
      <router-link
        v-for="cat in categoryOptions"
        :key="cat.key"
        v-slot="{ href }"
        :to="categoryHref(cat.value, pageLang)"
        custom
      >
        <a
          :href="href"
          class="chip"
          :class="{ 'chip--active': selectedCategory === cat.value }"
          :aria-current="selectedCategory === cat.value ? 'true' : undefined"
          @click="onCategoryLink($event, cat.value)"
        >
          {{ cat.label }}
        </a>
      </router-link>
    </nav>

    <div class="catalogue__layout">
      <!-- Filtres : colonne sur ordinateur, panneau plein écran sur mobile -->
      <aside
        id="catalogue-filters"
        ref="filtersPanel"
        class="filters"
        :class="{ 'filters--open': filtersOpen }"
        :aria-label="$t('catalogue.filters')"
        :role="filtersOpen ? 'dialog' : undefined"
        :aria-modal="filtersOpen ? 'true' : undefined"
      >
        <div class="filters__sheet-head">
          <span class="filters__sheet-title">{{ $t('catalogue.filters') }}</span>
          <q-btn
            flat
            round
            icon="ph:x"
            :aria-label="$t('catalogue.close_filters')"
            @click="filtersOpen = false"
          />
        </div>

        <div class="filters__body">
          <div class="filters__group">
            <fieldset class="filters__fieldset" data-testid="catalogue-stock">
              <legend class="filters__legend">{{ $t('catalogue.availability') }}</legend>
              <label v-for="opt in stockOptions" :key="String(opt.value)" class="filters__option">
                <input
                  type="radio"
                  name="stock"
                  :checked="selectedStock === opt.value"
                  :data-testid="`catalogue-stock-${opt.value ?? 'all'}`"
                  @change="onStockChange(opt.value)"
                />
                <span class="filters__option-label">{{ opt.label }}</span>
                <span v-if="opt.count != null" class="filters__count font-mono">{{
                  opt.count
                }}</span>
              </label>
            </fieldset>
          </div>

          <div class="filters__group">
            <fieldset class="filters__fieldset" data-testid="catalogue-condition">
              <legend class="filters__legend">{{ $t('catalogue.condition') }}</legend>
              <label
                v-for="opt in conditionOptions"
                :key="String(opt.value)"
                class="filters__option"
              >
                <input
                  type="radio"
                  name="condition"
                  :checked="selectedCondition === opt.value"
                  :data-testid="`catalogue-condition-${opt.value ?? 'all'}`"
                  @change="onConditionChange(opt.value)"
                />
                <span class="filters__option-label">{{ opt.label }}</span>
                <span v-if="opt.count != null" class="filters__count font-mono">{{
                  opt.count
                }}</span>
              </label>
            </fieldset>
          </div>

          <div v-if="manufacturerOptions.length > 0" class="filters__group">
            <fieldset class="filters__fieldset">
              <legend class="filters__legend">{{ $t('catalogue.manufacturer') }}</legend>
              <label class="filters__option">
                <input
                  type="radio"
                  name="manufacturer"
                  :checked="selectedManufacturer === null"
                  @change="onManufacturerChange(null)"
                />
                <span class="filters__option-label">{{ $t('catalogue.all_manufacturers') }}</span>
              </label>
              <label v-for="opt in visibleManufacturers" :key="opt.value" class="filters__option">
                <input
                  type="radio"
                  name="manufacturer"
                  :checked="selectedManufacturer === opt.value"
                  @change="onManufacturerChange(opt.value)"
                />
                <span class="filters__option-label">{{ opt.value }}</span>
                <span class="filters__count font-mono">{{ opt.count }}</span>
              </label>
              <button
                v-if="hiddenManufacturerCount > 0"
                type="button"
                class="text-link filters__more"
                @click="showAllManufacturers = true"
              >
                {{ $t('catalogue.more_manufacturers', { n: hiddenManufacturerCount }) }}
              </button>
            </fieldset>
          </div>

          <template v-for="facet in store.specFacets" :key="facet.key">
            <div v-if="facet.type === 'numeric'" class="filters__group">
              <label :for="`spec-${facet.key}`" class="filters__legend">
                {{ $t('catalogue.spec_min', { label: facet.label_fr }) }}
              </label>
              <select
                :id="`spec-${facet.key}`"
                class="field-input"
                :value="numericMin[facet.key] ?? ''"
                @change="onNumericSelect(facet.key, $event)"
              >
                <option value="">{{ $t('catalogue.any') }}</option>
                <option v-for="opt in numericOptions(facet)" :key="opt.value" :value="opt.value">
                  {{ opt.label }}
                </option>
              </select>
            </div>

            <div v-else class="filters__group">
              <fieldset class="filters__fieldset">
                <legend class="filters__legend">{{ facet.label_fr }}</legend>
                <label
                  v-for="val in facet.values ?? []"
                  :key="String(val.value_text)"
                  class="filters__option"
                >
                  <input
                    type="checkbox"
                    :checked="(enumSelections[facet.key] ?? []).includes(val.value_text ?? '')"
                    @change="
                      onEnumToggle(
                        facet.key,
                        val.value_text ?? '',
                        ($event.target as HTMLInputElement).checked,
                      )
                    "
                  />
                  <span class="filters__option-label">{{ val.value_text }}</span>
                  <span class="filters__count font-mono">{{ val.count }}</span>
                </label>
              </fieldset>
            </div>
          </template>

          <form class="filters__group" @submit.prevent="onPriceChange">
            <span class="filters__legend">{{
              $t('catalogue.price', { currency: currencyStore.reference })
            }}</span>
            <div class="filters__price">
              <div class="field">
                <label for="price-min" class="field__label">{{ $t('catalogue.min') }}</label>
                <input
                  id="price-min"
                  v-model.number="priceMin"
                  type="number"
                  min="0"
                  inputmode="numeric"
                  class="field-input font-mono"
                />
              </div>
              <div class="field">
                <label for="price-max" class="field__label">{{ $t('catalogue.max') }}</label>
                <input
                  id="price-max"
                  v-model.number="priceMax"
                  type="number"
                  min="0"
                  inputmode="numeric"
                  class="field-input font-mono"
                />
              </div>
            </div>
            <q-btn
              type="submit"
              outline
              color="primary"
              :label="$t('catalogue.apply')"
              class="filters__apply"
            />
          </form>

          <button type="button" class="text-link filters__reset" @click="resetFilters">
            {{ $t('catalogue.reset') }}
          </button>
        </div>

        <div class="filters__sheet-foot">
          <q-btn
            unelevated
            color="primary"
            class="full-width"
            :label="
              facetsCurrent
                ? $t('catalogue.see_results', { label: resultLabel })
                : $t('catalogue.apply')
            "
            @click="filtersOpen = false"
          />
        </div>
      </aside>

      <section class="catalogue__results" aria-labelledby="catalogue-title">
        <div class="catalogue__head">
          <div class="catalogue__heading">
            <h1 id="catalogue-title" class="page-title">{{ pageTitle }}</h1>
            <span v-if="!store.loading && !store.error" class="catalogue__count font-mono">
              {{ resultLabel }}
            </span>
          </div>
          <q-select
            :model-value="selectedSort"
            :options="sortOptions"
            :label="$t('catalogue.sort')"
            dense
            outlined
            emit-value
            map-options
            options-dense
            class="catalogue__sort"
            data-testid="catalogue-sort"
            @update:model-value="onSortChange"
          />
          <q-btn
            ref="filtersOpener"
            outline
            color="primary"
            icon="ph:sliders-horizontal"
            :label="
              activeFilters.length > 0
                ? $t('catalogue.filters_n', { n: activeFilters.length })
                : $t('catalogue.filters')
            "
            class="lt-md"
            aria-controls="catalogue-filters"
            :aria-expanded="filtersOpen"
            @click="filtersOpen = true"
          />
        </div>

        <div v-if="activeFilters.length > 0" class="catalogue__active">
          <button
            v-for="f in activeFilters"
            :key="f.key"
            type="button"
            class="active-filter"
            :aria-label="$t('catalogue.remove_filter', { label: f.label })"
            @click="f.remove()"
          >
            {{ f.label }}
            <q-icon name="ph:x" size="14px" />
          </button>
          <button type="button" class="text-link" @click="resetFilters">
            {{ $t('catalogue.clear_all') }}
          </button>
          <router-link
            v-if="filteredBrand"
            :to="`/marque/${filteredBrand.slug}`"
            class="text-link catalogue__brand-link"
            data-testid="catalogue-brand-page"
          >
            {{ $t('catalogue.brand_page', { name: filteredBrand.name }) }}
            <q-icon name="ph:arrow-right" size="14px" />
          </router-link>
        </div>

        <AppNotice
          v-if="store.approximate && store.filters.q"
          tone="info"
          dense
          class="catalogue__notice"
          data-testid="catalogue-approximate"
        >
          {{ $t('catalogue.approximate', { q: store.filters.q }) }}
        </AppNotice>

        <CartErrorToast v-model="cartError" />

        <!-- Chargement : squelettes à la forme des cartes -->
        <div v-if="store.loading" class="product-grid" aria-busy="true">
          <div v-for="n in 8" :key="n" class="skeleton-card">
            <q-skeleton square class="skeleton-card__media" />
            <q-skeleton type="text" width="40%" />
            <q-skeleton type="text" width="90%" />
            <q-skeleton type="text" width="55%" />
          </div>
        </div>

        <AppNotice v-else-if="store.error" tone="error">
          {{ store.error }}
          <template #action>
            <q-btn flat :label="$t('common.retry')" @click="store.search()" />
          </template>
        </AppNotice>

        <div v-else-if="store.items.length === 0" class="catalogue__empty">
          <q-icon name="ph:magnifying-glass" size="40px" class="text-subtle" />
          <h2>{{ $t('catalogue.no_match') }}</h2>
          <p>{{ $t('catalogue.no_match_hint') }}</p>
          <q-btn
            v-if="activeFilters.length > 0"
            outline
            color="primary"
            :label="$t('catalogue.clear_all')"
            @click="resetFilters"
          />
        </div>

        <div v-else class="product-grid">
          <ProductCard
            v-for="(product, index) in store.items"
            :key="product.id"
            :product="product"
            :eager="index < 2"
            @add-to-cart="onAddToCart"
            @compare-full="cartError = t('compare.full', { max: COMPARE_MAX })"
          />
        </div>

        <nav
          v-if="store.totalPages > 1"
          class="catalogue__pagination"
          :aria-label="$t('catalogue.pagination')"
        >
          <span class="font-mono text-subtle">{{
            $t('catalogue.page_of', { page: currentPage, total: store.totalPages })
          }}</span>
          <!-- Links (`to-fn`), rendered by the server: search engines reach
               every page; the route change loads it. -->
          <q-pagination
            :model-value="currentPage"
            :to-fn="pageLink"
            :max="store.totalPages"
            :max-pages="5"
            boundary-numbers
            direction-links
            flat
            color="secondary"
            active-design="unelevated"
            active-color="primary"
            active-text-color="white"
            class="font-mono"
          />
        </nav>
      </section>
    </div>
  </q-page>
</template>

<script setup lang="ts">
import CartErrorToast from '@/components/CartErrorToast.vue';
import { computed, onMounted, onServerPrefetch, ref, watch } from 'vue';
import { useMeta } from 'quasar';
import { breadcrumbList, cataloguePath, jsonLd } from '@/utils/seo';
import { useLocaleLinks, usePageLocale } from '@/composables/usePageMeta';
import { useShopPlace } from '@/composables/useShopPlace';
import { localText } from '@/utils/localSeo';
import { LOCALE_QUERY } from '@/i18n/locale';
import {
  catalogueCategoryChoices,
  categoryChildren,
  categoryLineage,
  categoryTargetId,
  mainCategoryId,
} from '@/utils/categories';
import { categoryHref, isPlainClick, PAGE_QUERY, pageQuery } from '@/utils/catalogueLinks';
import { useI18n } from 'vue-i18n';
import { intlLocale } from '@app/utils';
import { useShopModulesStore } from '@/stores/shopModules';
import { useModalSheet } from '@/composables/useModalSheet';
import { specSelectionsFromQuery } from '@/utils/catalogueQuery';
import { useRoute, useRouter, type LocationQuery } from 'vue-router';
import { useProductsStore } from '@/stores/products';
import { useCartStore } from '@/stores/cart';
import { useCurrencyStore } from '@/stores/currency';
import { useUiStore } from '@/stores/ui';
import { COMPARE_MAX } from '@/stores/compare';
import AppNotice from '@app/ui/AppNotice.vue';
import ProductCard from '@/components/ProductCard.vue';
import type { components } from '@app/api-types';

type ProductPublic = components['schemas']['ProductPublic'];
type SpecFacet = components['schemas']['SpecFacet'];

/** Fabricants affichés avant « Voir N autres ». */
const MANUFACTURERS_SHOWN = 6;

const store = useProductsStore();
const cartStore = useCartStore();
const currencyStore = useCurrencyStore();
const uiStore = useUiStore();
const { t, locale } = useI18n({ useScope: 'global' });
const shopModules = useShopModulesStore();
const route = useRoute();
const router = useRouter();

const searchQuery = ref<string>('');
const selectedManufacturer = ref<string | null>(null);
const selectedCategory = ref<string | null>(null);
// null = new and refurbished together.
const selectedCondition = ref<'new' | 'refurbished' | null>(null);
// Facets and count of the search for this category and words only: another
// category shows none while it loads (store.currentFacets).
const facetsCurrent = computed(() => store.facetsCurrent);
const currentFacets = computed(() => store.currentFacets);

// Counts of the current results (facets); null on « all » options.
const conditionOptions = computed(() => {
  const counts = currentFacets.value?.conditions ?? {};
  return [
    { label: t('catalogue.new_and_refurbished'), value: null, count: null },
    { label: t('catalogue.new'), value: 'new' as const, count: counts['new'] ?? null },
    {
      label: t('catalogue.refurbished'),
      value: 'refurbished' as const,
      count: counts['refurbished'] ?? null,
    },
  ];
});
// Where the stock is: our warehouse (fast) or the supplier (longer delivery).
type StockLocation = 'local' | 'supplier';
const selectedStock = ref<StockLocation | null>(null);

type SearchSort = 'relevance' | 'price_asc' | 'price_desc' | 'newest';
const SORTS: SearchSort[] = ['relevance', 'price_asc', 'price_desc', 'newest'];
const selectedSort = ref<SearchSort>('relevance');
const sortOptions = computed(() =>
  SORTS.map((value) => ({ value, label: t(`catalogue.sort_${value}`) })),
);
const STOCK_LABELS = computed<Record<StockLocation, string>>(() => ({
  local: t('catalogue.stock_local'),
  supplier: t('catalogue.stock_supplier'),
}));
const stockOptions = computed(() => {
  const counts = currentFacets.value?.stock ?? {};
  return [
    { label: t('catalogue.all_items'), value: null, count: null },
    { label: STOCK_LABELS.value.local, value: 'local' as const, count: counts['local'] ?? null },
    {
      label: STOCK_LABELS.value.supplier,
      value: 'supplier' as const,
      count: counts['supplier'] ?? null,
    },
  ];
});
// Spec filters: enum key → selected value_text[]; numeric key → minimum value.
const enumSelections = ref<Record<string, string[]>>({});
const numericMin = ref<Record<string, number | null>>({});
const priceMin = ref<number | ''>('');
const priceMax = ref<number | ''>('');
const cartError = ref<string | null>(null);
const filtersOpen = ref(false);
const filtersPanel = ref<HTMLElement | null>(null);
const filtersOpener = ref<{ $el?: HTMLElement } | null>(null);
// Mobile sheet = modal dialog: focus trapped, Escape, no scroll behind (U6).
useModalSheet(filtersOpen, filtersPanel, filtersOpener, '(min-width: 1024px)');
const showAllManufacturers = ref(false);

// The chips of the current level: the selected category's sub-categories,
// else its siblings; the top level without a selection.
const categoryOptions = computed(() =>
  catalogueCategoryChoices(store.categories, selectedCategory.value).map((c) => ({
    key: c.id,
    label: c.title ?? c.name,
    // A mirror's chip leads to its main category's page.
    value: categoryTargetId(c),
  })),
);
// Its ancestors (nearest last, each a way back up), and the category itself
// when it has sub-categories (shown selected before them).
const categoryLineageList = computed(() =>
  categoryLineage(store.categories, selectedCategory.value),
);
const categoryCrumbs = computed(() => {
  const chain = categoryLineageList.value;
  const current = chain[chain.length - 1];
  const hasChildren = !!current && categoryChildren(store.categories, current.id).length > 0;
  return chain
    .slice(0, hasChildren ? chain.length : -1)
    .map((c) => ({ id: c.id, label: c.title ?? c.name, current: c.id === current?.id }));
});

// Après les refs et `categoryOptions` : Quasar évalue ce callback dès l'appel,
// une déclaration `const` plus bas serait lue avant son initialisation.
const pageLang = usePageLocale();
const localizedLinks = useLocaleLinks();
const place = useShopPlace();
useMeta(() => {
  const shop = shopModules.config.shop_name || 'Natimai';
  // A category page has its own title and description (it is indexed).
  const lineage = categoryLineageList.value;
  const category = selectedCategory.value ? lineage[lineage.length - 1] : undefined;
  const name = category ? (category.title ?? category.name) : null;
  const title = name
    ? localText(t, 'catalogue.category_meta_title', place.value, { name, shop })
    : t('catalogue.meta_title', { shop });
  const description = name
    ? category?.description?.trim() ||
      localText(t, 'catalogue.category_meta_description', place.value, { name })
    : t('catalogue.meta_description');
  const meta: Record<string, { name?: string; property?: string; content: string }> = {
    description: { name: 'description', content: description },
    ogTitle: { property: 'og:title', content: title },
    ogDescription: { property: 'og:description', content: description },
    ogType: { property: 'og:type', content: 'website' },
  };
  const link: Record<string, { rel: string; href: string; hreflang?: string }> = {};
  const script: Record<string, Record<string, string>> = {};
  // Filters, sort and pages are facets of one listing: a category's page is
  // its own canonical (`/catalogue?cat=<id>`, the sitemap lists it), the
  // rest of the catalogue has `/catalogue`.
  // An internal search's results (`?q=`) are not a page to index — endless
  // and thin — but their products are worth following: `noindex, follow`,
  // without canonical or `hreflang` links (as `usePageMeta` does).
  const q = route.query['q'];
  if (typeof q === 'string' && q.trim()) {
    meta['robots'] = { name: 'robots', content: 'noindex, follow' };
  } else {
    const localized = localizedLinks(cataloguePath(selectedCategory.value));
    if (localized) {
      meta['ogUrl'] = { property: 'og:url', content: localized.canonical };
      Object.assign(link, localized.link);
    }
  }
  const crumbs = [
    { name: t('layout.home'), path: '/' },
    { name: t('layout.catalogue'), path: '/catalogue' },
  ];
  for (const category of categoryLineageList.value) {
    crumbs.push({ name: category.title ?? category.name, path: cataloguePath(category.id) });
  }
  const breadcrumb = breadcrumbList(crumbs, pageLang.value);
  if (breadcrumb) script['ldBreadcrumb'] = jsonLd(breadcrumb);
  return { title, meta, link, script };
});

const pageTitle = computed(() => {
  if (store.filters.q) return t('catalogue.results_for', { q: store.filters.q });
  const chain = categoryLineageList.value;
  const cat = chain[chain.length - 1];
  return cat ? (cat.title ?? cat.name) : t('catalogue.title');
});

const resultLabel = computed(() =>
  t(
    'catalogue.results',
    { n: new Intl.NumberFormat(intlLocale()).format(store.count) },
    store.count,
  ),
);

const manufacturerOptions = computed(() => {
  const mfrs = currentFacets.value?.manufacturers ?? {};
  return Object.entries(mfrs)
    .sort((a, b) => b[1] - a[1])
    .map(([value, count]) => ({ value, count }));
});

const visibleManufacturers = computed(() => {
  const all = manufacturerOptions.value;
  if (showAllManufacturers.value || all.length <= MANUFACTURERS_SHOWN + 1) return all;
  const shown = all.slice(0, MANUFACTURERS_SHOWN);
  // Le fabricant choisi reste visible même s'il est au-delà de la coupure.
  const selected = all.find((o) => o.value === selectedManufacturer.value);
  if (selected && !shown.includes(selected)) shown.push(selected);
  return shown;
});

const hiddenManufacturerCount = computed(
  () => manufacturerOptions.value.length - visibleManufacturers.value.length,
);

function numericOptions(facet: SpecFacet): { label: string; value: number }[] {
  const seen = new Set<number>();
  const opts: { label: string; value: number }[] = [];
  for (const v of facet.values ?? []) {
    if (v.value_numeric == null) continue;
    const num = Number.parseFloat(v.value_numeric);
    if (!Number.isFinite(num) || seen.has(num)) continue;
    seen.add(num);
    opts.push({
      label: t('catalogue.and_more', {
        value: `${num}${facet.unit ? ' ' + facet.unit : ''}`,
        n: v.count,
      }),
      value: num,
    });
  }
  return opts.sort((a, b) => a.value - b.value);
}

/** Build the `specs` search payload: enum → key:[values], numeric → key_min:value. */
function buildSpecs(): Record<string, unknown> {
  const specs: Record<string, unknown> = {};
  for (const [key, vals] of Object.entries(enumSelections.value)) {
    if (vals.length > 0) specs[key] = vals;
  }
  for (const [key, min] of Object.entries(numericMin.value)) {
    if (min != null) specs[`${key}_min`] = min;
  }
  return specs;
}

type ActiveFilter = { key: string; label: string; remove: () => void };

/** Filtres en cours, affichés en puces retirables au-dessus de la grille. */
const activeFilters = computed<ActiveFilter[]>(() => {
  const list: ActiveFilter[] = [];
  const q = store.filters.q;
  if (q) {
    list.push({
      key: 'q',
      label: `« ${q} »`,
      remove: () => {
        searchQuery.value = '';
        void store.applyFilters({ q: null }).then(syncQueryParams);
      },
    });
  }
  if (selectedStock.value) {
    list.push({
      key: 'stock',
      label: STOCK_LABELS.value[selectedStock.value],
      remove: () => void onStockChange(null),
    });
  }
  if (selectedCondition.value) {
    list.push({
      key: 'cond',
      label: selectedCondition.value === 'new' ? t('catalogue.new') : t('catalogue.refurbished'),
      remove: () => void onConditionChange(null),
    });
  }
  if (selectedManufacturer.value) {
    list.push({
      key: 'mfr',
      label: selectedManufacturer.value,
      remove: () => void onManufacturerChange(null),
    });
  }
  for (const facet of store.specFacets) {
    for (const value of enumSelections.value[facet.key] ?? []) {
      list.push({
        key: `enum-${facet.key}-${value}`,
        label: value,
        remove: () => onEnumToggle(facet.key, value, false),
      });
    }
    const min = numericMin.value[facet.key];
    if (min != null) {
      list.push({
        key: `num-${facet.key}`,
        label: t('catalogue.spec_and_more', {
          label: facet.label_fr,
          value: `${min}${facet.unit ? ' ' + facet.unit : ''}`,
        }),
        remove: () => onNumericChange(facet.key, null),
      });
    }
  }
  const { price_min: pMin, price_max: pMax } = store.filters;
  if (pMin != null || pMax != null) {
    const label =
      pMin != null && pMax != null
        ? t('catalogue.price_between', {
            min: currencyStore.format(pMin),
            max: currencyStore.format(pMax),
          })
        : pMin != null
          ? t('catalogue.price_from', { min: currencyStore.format(pMin) })
          : t('catalogue.price_to', { max: currencyStore.format(pMax ?? 0) });
    list.push({
      key: 'price',
      label,
      remove: () => {
        priceMin.value = '';
        priceMax.value = '';
        void onPriceChange();
      },
    });
  }
  return list;
});

const currentPage = computed(() => store.currentPage);

/** Address of a page of the current listing (filters and `lang` kept, no
 *  `page` for the first); the route watcher below loads it. */
function pageLink(page: number) {
  const target = Math.min(Math.max(page, 1), Math.max(store.totalPages, 1));
  return { path: route.path, query: pageQuery(stateQuery(), target) };
}

async function onConditionChange(val: 'new' | 'refurbished' | null) {
  selectedCondition.value = val;
  await store.applyFilters({ condition: val });
  syncQueryParams();
}

async function onSortChange(val: SearchSort) {
  selectedSort.value = val;
  await store.applyFilters({ sort: val });
  syncQueryParams();
}

async function onStockChange(val: StockLocation | null) {
  selectedStock.value = val;
  await store.applyFilters({ stock: val });
  syncQueryParams();
}

async function onManufacturerChange(val: string | null) {
  selectedManufacturer.value = val;
  await store.applyFilters({ manufacturer: val });
  syncQueryParams();
}

/** A chip's plain click filters in place (the other filters kept, no
 *  reload); a ctrl- or middle-click opens the category page as a link. */
function onCategoryLink(event: MouseEvent, catId: string | null) {
  if (!isPlainClick(event)) return;
  event.preventDefault();
  void onCategoryChange(catId);
}

async function onCategoryChange(catId: string | null) {
  if (catId === selectedCategory.value) return;
  selectedCategory.value = catId;
  // Spec facets are per-category — reset any previous spec selection.
  enumSelections.value = {};
  numericMin.value = {};
  // Together: the search shows its skeleton at once. Run one after the
  // other, the previous category's products stayed under the new title for
  // the time of the spec-filters request.
  await Promise.all([
    store.loadSpecFacets(catId),
    store.applyFilters({ category_id: catId, specs: {} }),
  ]);
  syncQueryParams();
}

function onSpecChange() {
  void store.applyFilters({ specs: buildSpecs() });
  syncQueryParams();
}

function onNumericSelect(key: string, event: Event) {
  const raw = (event.target as HTMLSelectElement).value;
  onNumericChange(key, raw === '' ? null : Number(raw));
}

function onNumericChange(key: string, value: number | null) {
  numericMin.value = { ...numericMin.value, [key]: value };
  onSpecChange();
}

function onEnumToggle(key: string, value: string, checked: boolean) {
  const current = enumSelections.value[key] ?? [];
  const next = checked ? [...current, value] : current.filter((v) => v !== value);
  enumSelections.value = { ...enumSelections.value, [key]: next };
  onSpecChange();
}

async function onPriceChange() {
  await store.applyFilters({
    price_min: priceMin.value === '' ? null : priceMin.value,
    price_max: priceMax.value === '' ? null : priceMax.value,
  });
  syncQueryParams();
}

async function resetFilters() {
  searchQuery.value = '';
  selectedManufacturer.value = null;
  selectedCategory.value = null;
  selectedCondition.value = null;
  selectedStock.value = null;
  enumSelections.value = {};
  numericMin.value = {};
  priceMin.value = '';
  priceMax.value = '';
  showAllManufacturers.value = false;
  await store.loadSpecFacets(null);
  await store.applyFilters({
    q: null,
    manufacturer: null,
    category_id: null,
    in_stock: null,
    stock: null,
    condition: null,
    price_min: null,
    price_max: null,
    specs: {},
  });
  void router.replace({ query: stateQuery() });
}

function stateQuery(): Record<string, string> {
  const query: Record<string, string> = {};
  // The page's language stays in its address (`?lang=en`) while filtering.
  const lang = route.query[LOCALE_QUERY];
  if (typeof lang === 'string') query[LOCALE_QUERY] = lang;
  if (searchQuery.value) query['q'] = searchQuery.value;
  if (selectedManufacturer.value) query['mfr'] = selectedManufacturer.value;
  if (selectedCategory.value) query['cat'] = selectedCategory.value;
  if (selectedCondition.value) query['cond'] = selectedCondition.value;
  if (selectedStock.value) query['stock'] = selectedStock.value;
  if (selectedSort.value !== 'relevance') query['tri'] = selectedSort.value;
  // Every filter is in the URL (audit 2026-11): a shared link, a reload or
  // « back » shows the same selection — the price used to survive unseen.
  if (priceMin.value !== '') query['pmin'] = String(priceMin.value);
  if (priceMax.value !== '') query['pmax'] = String(priceMax.value);
  for (const [key, values] of Object.entries(enumSelections.value)) {
    if (values.length > 0) query[`f.${key}`] = values.join('|');
  }
  for (const [key, min] of Object.entries(numericMin.value)) {
    if (min != null) query[`min.${key}`] = String(min);
  }
  if (store.currentPage > 1) query['page'] = String(store.currentPage);
  return query;
}

function queryNumber(raw: unknown): number | '' {
  if (typeof raw !== 'string' || raw.trim() === '') return '';
  const value = Number(raw);
  return Number.isFinite(value) && value >= 0 ? value : '';
}

function syncQueryParams() {
  void router.replace({ query: stateQuery() });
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

/**
 * An old or shared link to a mirror (`?cat=<mirror>`): the page is its main
 * category's, so the canonical URL and the breadcrumb are that one's, and
 * the address bar is corrected in the browser.
 */
function settleMirrorCategory() {
  const main = mainCategoryId(store.categories, selectedCategory.value);
  if (main === selectedCategory.value) return;
  selectedCategory.value = main;
  if (!import.meta.env.SSR && route.name === 'catalogue') {
    void router.replace({ query: { ...route.query, cat: main ?? undefined } });
  }
}

function initFromQuery(query: LocationQuery = route.query) {
  const q = query['q'];
  const mfr = query['mfr'];
  const cat = query['cat'];
  searchQuery.value = typeof q === 'string' ? q : '';
  selectedManufacturer.value = typeof mfr === 'string' ? mfr : null;
  selectedCategory.value = typeof cat === 'string' ? cat : null;
  const cond = query['cond'];
  selectedCondition.value = cond === 'new' || cond === 'refurbished' ? cond : null;
  const stock = query['stock'];
  selectedStock.value = stock === 'local' || stock === 'supplier' ? stock : null;
  const sort = query['tri'];
  selectedSort.value = SORTS.find((value) => value === sort) ?? 'relevance';
  priceMin.value = queryNumber(query['pmin']);
  priceMax.value = queryNumber(query['pmax']);
  const specs = specSelectionsFromQuery(query);
  enumSelections.value = specs.enums;
  numericMin.value = specs.mins;
  const page = Number(query['page']);
  store.currentPage = Number.isInteger(page) && page > 1 ? page : 1;
}

async function loadCatalogueData() {
  initFromQuery();
  // One search, on the page of the URL (two used to run: page 1 flashed),
  // started with the categories and spec filters rather than after them: a
  // category picked in the menu showed the previous products under its
  // title until those requests answered.
  const urlPage = Number(route.query['page']);
  // The categories are usually loaded already (client navigation): a mirror
  // id is then replaced before any request; else once they are.
  settleMirrorCategory();
  await Promise.all([
    store.loadCategories(),
    store.loadSpecFacets(selectedCategory.value),
    store.applyFilters(
      {
        q: searchQuery.value || null,
        manufacturer: selectedManufacturer.value,
        category_id: selectedCategory.value,
        condition: selectedCondition.value,
        stock: selectedStock.value,
        sort: selectedSort.value,
        price_min: priceMin.value === '' ? null : priceMin.value,
        price_max: priceMax.value === '' ? null : priceMax.value,
        specs: buildSpecs(),
      },
      Number.isInteger(urlPage) && urlPage > 1 ? urlPage : 1,
    ),
  ]);
  settleMirrorCategory();
}

// La recherche de l'en-tête (ou un lien) change l'URL : on recharge alors le
// catalogue depuis l'URL, en ignorant les URL que la page a elle-même écrites.
watch(
  () => route.query,
  (query) => {
    if (route.name !== 'catalogue') return;
    const current = stateQuery();
    const keys = new Set([...Object.keys(query), ...Object.keys(current)]);
    const changed = [...keys].filter((k) => (query[k] ?? undefined) !== current[k]);
    if (changed.length === 0) return;
    // Another page of the same listing (a pagination link): only the search.
    if (changed.every((k) => k === PAGE_QUERY)) {
      const page = Number(query[PAGE_QUERY]);
      void store.setPage(Number.isInteger(page) && page > 1 ? page : 1);
      return;
    }
    void loadCatalogueData();
  },
);

// Product names and category titles follow the visitor's language (R9 / T3).
watch(locale, () => void loadCatalogueData());

// A brand filter leads to the brand's page when the shop lists one: the
// search answers it (any spelling or alias of the brand), in the server
// render too. Read from the store, as the active filters are, so the
// hydration shows what the server rendered; hidden as soon as the filter
// goes or changes to another manufacturer, before the next answer.
const filteredBrand = computed(() => store.filteredBrandPage);

onServerPrefetch(loadCatalogueData);

onMounted(async () => {
  await loadCatalogueData();
});
</script>

<style scoped lang="scss">
.catalogue {
  padding-top: 20px;
  padding-bottom: 72px;
}

.catalogue__cats {
  display: flex;
  gap: 8px;
  overflow-x: auto;
  scrollbar-width: none;
  margin: 0 -40px;
  padding: 0 40px 4px;

  &::-webkit-scrollbar {
    display: none;
  }

  @media (max-width: 599px) {
    margin: 0 -16px;
    padding: 0 16px 4px;
  }
}

.chip--parent {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--n-ink-3);
}

.chip {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  height: 36px;
  padding: 0 16px;
  border: 1px solid var(--n-line);
  border-radius: var(--n-radius-pill);
  background: transparent;
  color: var(--n-ink-2);
  font: inherit;
  font-size: 14px;
  font-weight: 500;
  white-space: nowrap;
  text-decoration: none;
  cursor: pointer;
  transition:
    border-color 0.2s ease,
    color 0.2s ease,
    transform 0.16s cubic-bezier(0.16, 1, 0.3, 1);

  &:hover {
    border-color: var(--n-line-2);
    color: var(--n-ink);
  }

  &:active {
    transform: scale(0.98);
  }

  &--active,
  &--active:hover {
    border-color: var(--n-ink);
    background: var(--n-ink);
    color: var(--n-on-ink);
  }
}

.catalogue__layout {
  margin-top: 36px;
  display: grid;
  grid-template-columns: 248px minmax(0, 1fr);
  gap: 48px;
  align-items: start;

  @media (max-width: 1023px) {
    margin-top: 24px;
    grid-template-columns: minmax(0, 1fr);
  }
}

// Filtres
.filters__fieldset {
  margin: 0;
  padding: 0;
  border: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.filters__body {
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.filters__group {
  margin: 0;
  padding: 0;
  border: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;

  & + & {
    padding-top: 24px;
    border-top: 1px solid var(--n-line);
  }
}

.filters__legend {
  padding: 0;
  margin-bottom: 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--n-ink);
}

.filters__option {
  min-height: 28px;
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 14px;
  cursor: pointer;

  input {
    flex-shrink: 0;
    width: 16px;
    height: 16px;
    margin: 0;
    accent-color: var(--n-accent);
    cursor: pointer;
  }
}

.filters__option-label {
  flex-grow: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.filters__count {
  font-size: 12px;
  color: var(--n-ink-3);
}

.filters__more {
  align-self: flex-start;
  margin-top: 4px;
}

.filters__price {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.filters__apply {
  margin-top: 4px;
  min-height: 40px;
}

.filters__reset {
  align-self: flex-start;
}

.filters__sheet-head,
.filters__sheet-foot {
  display: none;
}

@media (max-width: 1023px) {
  .filters {
    display: none;
  }

  .filters--open {
    position: fixed;
    inset: 0;
    z-index: 3000; // au-dessus de l'en-tête Quasar (2000)
    display: flex;
    flex-direction: column;
    background: var(--n-surface);
  }

  .filters__sheet-head {
    flex-shrink: 0;
    height: 56px;
    padding: 0 8px 0 16px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    border-bottom: 1px solid var(--n-line);
  }

  .filters__sheet-title {
    font-size: 16px;
    font-weight: 600;
  }

  .filters__body {
    flex-grow: 1;
    overflow-y: auto;
    padding: 24px 16px;
  }

  .filters__sheet-foot {
    flex-shrink: 0;
    display: block;
    padding: 12px 16px 20px;
    border-top: 1px solid var(--n-line);

    .q-btn {
      min-height: 48px;
    }
  }
}

// Champs
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.field__label {
  font-size: 12px;
  color: var(--n-ink-2);
}

.field-input {
  width: 100%;
  height: 40px;
  padding: 0 10px;
  border: 1px solid var(--n-line-2);
  border-radius: var(--n-radius);
  background: var(--n-surface);
  color: var(--n-ink);
  font: inherit;
  font-size: 14px;
  outline: 0;
  transition:
    border-color 0.2s ease,
    box-shadow 0.2s ease;

  &:focus {
    border-color: var(--n-accent);
    box-shadow: 0 0 0 3px var(--n-accent-soft);
  }

  @media (max-width: 1023px) {
    height: 44px;
    font-size: 16px;
  }
}

// Résultats
.catalogue__results {
  display: flex;
  flex-direction: column;
  gap: 20px;
  min-width: 0;
}

.catalogue__head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px 16px;
}

.catalogue__heading {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 14px;
  min-width: 0;
}

.catalogue__sort {
  min-width: 190px;
  margin-left: auto;
}

/* Téléphone : le titre garde toute la largeur, tri et filtres en dessous. */
@media (max-width: 1023px) {
  .catalogue__heading {
    flex-basis: 100%;
  }

  .catalogue__sort {
    flex: 1;
    min-width: 0;
    margin-left: 0;
  }
}

.catalogue__count {
  font-size: 13px;
  color: var(--n-ink-3);
}

.catalogue__active {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.catalogue__brand-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.active-filter {
  height: 32px;
  padding: 0 10px 0 12px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 0;
  border-radius: var(--n-radius-pill);
  background: var(--n-accent-soft);
  color: var(--n-accent);
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: transform 0.16s cubic-bezier(0.16, 1, 0.3, 1);

  &:active {
    transform: scale(0.97);
  }
}

.text-link {
  padding: 0;
  border: 0;
  background: none;
  color: var(--n-ink-2);
  font: inherit;
  font-size: 13px;
  text-decoration: underline;
  text-underline-offset: 3px;
  cursor: pointer;

  &:hover {
    color: var(--n-accent);
  }
}

.catalogue__empty {
  padding: 72px 16px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  text-align: center;

  h2 {
    margin: 8px 0 0;
    font-size: 18px;
    font-weight: 600;
    line-height: 1.3;
  }

  p {
    margin: 0 0 12px;
    color: var(--n-ink-2);
  }
}

.catalogue__pagination {
  margin-top: 40px;
  padding-top: 24px;
  border-top: 1px solid var(--n-line);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  font-size: 13px;

  @media (max-width: 599px) {
    flex-direction: column;
  }
}
</style>
