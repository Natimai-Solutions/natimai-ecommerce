import { defineStore } from 'pinia';
import { ref, computed } from 'vue';
import type { components } from '@app/api-types';
import {
  searchProducts,
  getCategories,
  getCategorySpecFacets,
  type CategoryPublic,
} from '@/api/products';
import { gt } from '@/i18n/global';
import { apiErrorMessage } from '@/utils/errors';
import { withoutDanglingMirrors } from '@/utils/categories';

type ProductPublic = components['schemas']['ProductPublic'];
type ProductSearchRequest = components['schemas']['ProductSearchRequest'];
type ProductSearchFacets = components['schemas']['ProductSearchFacets'];
type ProductSearchBrandPage = components['schemas']['ProductSearchBrandPage'];
type SpecFacet = components['schemas']['SpecFacet'];

const PAGE_SIZE = 24;

/** The set of products a search's facets describe: its category and words. */
function facetsKeyOf(f: { category_id?: string | null; q?: string | null }): string {
  return JSON.stringify([f.category_id ?? null, f.q ?? null]);
}

export const useProductsStore = defineStore('products', () => {
  const items = ref<ProductPublic[]>([]);
  const count = ref(0);
  const facets = ref<ProductSearchFacets | null>(null);
  /** Nothing had the words searched: the results only resemble them. */
  const approximate = ref(false);
  /** The page of the filtered manufacturer's brand, resolved by the server
   *  (aliases and spellings included): kept in the store so the server
   *  render and the hydration show the same link. */
  const brandPage = ref<ProductSearchBrandPage | null>(null);
  /** The manufacturer filter `brandPage` answers. */
  const brandPageFor = ref<string | null>(null);
  const categories = ref<CategoryPublic[]>([]);
  const specFacets = ref<SpecFacet[]>([]);
  const loading = ref(false);
  const error = ref<string | null>(null);

  const filters = ref<Omit<ProductSearchRequest, 'limit' | 'offset'>>({
    q: null,
    category_id: null,
    manufacturer: null,
    price_min: null,
    price_max: null,
    in_stock: null,
    stock: null,
    condition: null,
    specs: {},
    // Défaut du backend : un même article vendu par plusieurs fournisseurs
    // n'apparaît qu'une fois, à sa meilleure offre.
    group_offers: true,
    // The catalogue shows its filters: their counts come with the results.
    with_facets: true,
    sort: 'relevance',
  });
  const currentPage = ref(1);
  /** The category and words `facets` and `count` describe, set when a search
   *  answers (null after a failure). In the store, so the server render sends
   *  it with the facets. */
  const facetsFor = ref<string | null>(null);
  /** Whether `facets`/`count` describe the current category and words. The
   *  previous answer stays while the next one loads: another category showed
   *  the previous one's manufacturers and counts under its title. Another
   *  filter, page, sort or language within it keeps them on screen (the option
   *  just clicked does not vanish while the search runs). */
  const facetsCurrent = computed(
    () => facetsFor.value !== null && facetsFor.value === facetsKeyOf(filters.value),
  );
  const currentFacets = computed(() => (facetsCurrent.value ? facets.value : null));

  const totalPages = computed(() => Math.ceil(count.value / PAGE_SIZE));
  /** The brand link to show: only the one resolved for the current filter,
   *  so another manufacturer picked (answer pending, or the search failed)
   *  never shows the previous brand's link. */
  const filteredBrandPage = computed(() =>
    filters.value.manufacturer && brandPageFor.value === filters.value.manufacturer
      ? brandPage.value
      : null,
  );

  /** Only the latest search writes: typing fast, an older answer arriving
   *  last showed results for a query no longer in the box (F2). */
  let latestSearch = 0;

  async function search(overrides?: Partial<ProductSearchRequest>) {
    const call = ++latestSearch;
    loading.value = true;
    error.value = null;
    try {
      const req: ProductSearchRequest = {
        ...filters.value,
        limit: PAGE_SIZE,
        offset: (currentPage.value - 1) * PAGE_SIZE,
        ...overrides,
      };
      const resp = await searchProducts(req);
      if (call !== latestSearch) return;
      items.value = resp.data ?? [];
      count.value = resp.count;
      facets.value = resp.facets ?? null;
      facetsFor.value = facetsKeyOf(req);
      approximate.value = resp.approximate ?? false;
      brandPage.value = resp.brand_page ?? null;
      brandPageFor.value = req.manufacturer ?? null;
    } catch (e) {
      if (call !== latestSearch) return;
      brandPage.value = null;
      brandPageFor.value = null;
      facetsFor.value = null;
      // Never axios' English « Request failed with status code 503 » (U2).
      error.value = apiErrorMessage(e) ?? gt('stores.catalogue_unavailable');
    } finally {
      if (call === latestSearch) loading.value = false;
    }
  }

  async function setPage(page: number) {
    currentPage.value = page;
    await search();
  }

  async function applyFilters(newFilters: Partial<typeof filters.value>, page = 1) {
    filters.value = { ...filters.value, ...newFilters };
    currentPage.value = page;
    await search();
  }

  /** The load under way, shared by the callers that ask meanwhile (the page
   *  and the footer during one server render). */
  let categoriesPending: Promise<void> | null = null;

  async function loadCategories(options: { force?: boolean } = {}) {
    if (categories.value.length > 0 && !options.force) return;
    if (categoriesPending && !options.force) return categoriesPending;
    const load: Promise<void> = (async () => {
      try {
        const resp = await getCategories();
        // Merged (A12) or switched-off categories stay in base for the supplier
        // sync but have no place in the storefront filter.
        categories.value = withoutDanglingMirrors(
          (resp.data ?? []).filter(
            (c) => c.is_active !== false && c.is_admin_active !== false && !c.merged_into_id,
          ),
        );
      } catch {
        // non-critical
      }
    })().finally(() => {
      if (categoriesPending === load) categoriesPending = null;
    });
    categoriesPending = load;
    return load;
  }

  /** The category `specFacets` belong to. */
  let specFacetsFor: string | null = null;

  /** Load the spec facets (CPU, RAM…) for a category, or clear them when null.
   *  Another category's filters are cleared at once, never shown while the
   *  new ones load; only the answer for the latest category is kept. */
  async function loadSpecFacets(categoryId: string | null) {
    if (categoryId !== specFacetsFor) {
      specFacets.value = [];
      specFacetsFor = categoryId;
    }
    if (!categoryId) return;
    try {
      const resp = await getCategorySpecFacets(categoryId);
      if (specFacetsFor === categoryId) specFacets.value = resp.specs ?? [];
    } catch {
      if (specFacetsFor === categoryId) specFacets.value = [];
    }
  }

  return {
    items,
    count,
    facets,
    approximate,
    brandPage,
    brandPageFor,
    filteredBrandPage,
    facetsFor,
    facetsCurrent,
    currentFacets,
    categories,
    specFacets,
    loading,
    error,
    filters,
    currentPage,
    totalPages,
    search,
    setPage,
    applyFilters,
    loadCategories,
    loadSpecFacets,
  };
});
