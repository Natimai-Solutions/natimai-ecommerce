import { gt } from '@/i18n/global';
import { extractApiError } from '@/api/errors';
import { defineStore } from 'pinia';
import { ref } from 'vue';
import {
  createAdminProduct,
  getPriceHistory,
  getProduct,
  listProducts,
  publishDraftProducts,
  releaseFieldLock,
  setProductActive,
  setProductOrigin,
  setProductsPublished,
  setProductsSaleMode,
  updateAdminProduct,
  type PriceHistoryEntry,
  type ProductFormValues,
  type ProductPublic,
  type PublishResponse,
} from '@/api/products';

const PAGE_SIZE = 25;

export type ActiveFilter = 'all' | 'active' | 'enriched' | 'hidden' | 'inactive' | 'draft';

/** Filtre par mode de vente (lot C) : le mode propre du produit. */
export type SaleModeFilter = 'all' | 'direct' | 'quote';

/** Content filters (lot 3 of the AI writing), combined: an AI draft waits,
 *  no long text, the supplier's raw title, not enriched by Icecat. */
export type ContentFilter = 'ai_draft' | 'no_long_text' | 'raw_title' | 'no_icecat';

/** Tri serveur de la liste (vide = plus récents d'abord). */
export type ProductSort =
  | ''
  | 'price_desc'
  | 'price_asc'
  | 'cost_desc'
  | 'margin_desc'
  | 'margin_asc'
  | 'margin_pct_desc'
  | 'margin_pct_asc';

export const useProductsStore = defineStore('products', () => {
  const items = ref<ProductPublic[]>([]);
  const totalCount = ref(0);
  const loading = ref(false);
  const error = ref<string | null>(null);
  const togglingIds = ref<Set<string>>(new Set());
  const savingOriginIds = ref<Set<string>>(new Set());

  const search = ref('');
  const activeFilter = ref<ActiveFilter>('all');
  const sort = ref<ProductSort>('');
  const saleModeFilter = ref<SaleModeFilter>('all');
  const contentFilters = ref<ContentFilter[]>([]);
  const page = ref(1);

  async function fetchPage() {
    loading.value = true;
    error.value = null;
    try {
      const term = search.value.trim();
      // URLSearchParams: `content` repeats (see `listProducts`).
      const params = new URLSearchParams({
        skip: String((page.value - 1) * PAGE_SIZE),
        limit: String(PAGE_SIZE),
        include_archived: 'true',
      });
      if (activeFilter.value !== 'all') params.set('status', activeFilter.value);
      if (term) params.set('search', term);
      if (sort.value) params.set('sort', sort.value);
      if (saleModeFilter.value !== 'all') params.set('sale_mode', saleModeFilter.value);
      for (const name of contentFilters.value) params.append('content', name);
      const result = await listProducts(params);
      items.value = result.data;
      totalCount.value = result.count;
    } catch (err: unknown) {
      error.value = extractApiError(err) ?? gt('common.load_failed');
    } finally {
      loading.value = false;
    }
  }

  async function toggleActive(product: ProductPublic) {
    const next = !product.is_admin_active;
    togglingIds.value.add(product.id);
    try {
      await setProductActive(product.id, next);
      product.is_admin_active = next;
      // The « Vitrine » column reads the server's verdict (storefront_blockers):
      // reload it, as for the variants this toggle hides or shows.
      void fetchPage();
    } catch (err: unknown) {
      error.value = extractApiError(err) ?? gt('common.save_failed');
    } finally {
      togglingIds.value.delete(product.id);
      togglingIds.value = new Set(togglingIds.value);
    }
  }

  async function updateOriginPlace(product: ProductPublic, placeId: string | null) {
    savingOriginIds.value.add(product.id);
    savingOriginIds.value = new Set(savingOriginIds.value);
    try {
      await setProductOrigin(product.id, placeId);
      product.supplier_place_id = placeId;
    } catch (err: unknown) {
      error.value = extractApiError(err) ?? gt('common.save_failed');
    } finally {
      savingOriginIds.value.delete(product.id);
      savingOriginIds.value = new Set(savingOriginIds.value);
    }
  }

  /** Create a manual product via the admin endpoint, then refresh the list. */
  async function createProduct(payload: ProductFormValues): Promise<ProductPublic> {
    const data = await createAdminProduct(payload);
    await fetchPage();
    return data;
  }

  /** Update a product; edited fields are locked against the supplier sync. */
  async function updateProduct(id: string, changed: ProductFormValues): Promise<void> {
    await updateAdminProduct(id, changed);
    await fetchPage();
  }

  /**
   * Show products on the storefront as they stand, without waiting for Icecat
   * (or take that back with `published = false`). Manual products are always
   * visible; this only matters for supplier-synced rows Icecat has not enriched.
   */
  async function publishProducts(ids: string[], published = true): Promise<number> {
    const updated = await setProductsPublished(ids, published);
    await fetchPage();
    return updated;
  }

  /** Sell products on quote only, or directly again (lot C). */
  async function setSaleMode(ids: string[], saleMode: 'direct' | 'quote'): Promise<number> {
    const updated = await setProductsSaleMode(ids, saleMode);
    await fetchPage();
    return updated;
  }

  /**
   * Release one field lock. The admin value stays until the next supplier sync
   * or Icecat enrichment brings the supplier value back — nothing is restored
   * on the spot. Returns the refreshed product.
   */
  async function releaseOverride(id: string, field: string): Promise<ProductPublic> {
    const data = await releaseFieldLock(id, field);
    await fetchPage();
    return data;
  }

  /** Journal des prix d'un article, du plus récent au plus ancien. */
  async function priceHistory(id: string): Promise<PriceHistoryEntry[]> {
    return getPriceHistory(id);
  }

  /** Sortir des brouillons ; la vitrine applique ensuite ses conditions habituelles. */
  async function publishDrafts(ids: string[]): Promise<PublishResponse> {
    const data = await publishDraftProducts(ids);
    await fetchPage();
    return data;
  }

  /** One product as the list serves it (to open its form from a link). */
  async function fetchOne(id: string): Promise<ProductPublic> {
    return getProduct(id);
  }

  function setPage(n: number) {
    page.value = n;
    void fetchPage();
  }

  function applyFilters(next: {
    search?: string;
    activeFilter?: ActiveFilter;
    sort?: ProductSort;
    saleMode?: SaleModeFilter;
    content?: ContentFilter[];
  }) {
    if (next.search !== undefined) search.value = next.search;
    if (next.activeFilter !== undefined) activeFilter.value = next.activeFilter;
    if (next.sort !== undefined) sort.value = next.sort;
    if (next.saleMode !== undefined) saleModeFilter.value = next.saleMode;
    if (next.content !== undefined) contentFilters.value = next.content;
    page.value = 1;
    void fetchPage();
  }

  return {
    items,
    totalCount,
    loading,
    error,
    togglingIds,
    savingOriginIds,
    search,
    activeFilter,
    sort,
    saleModeFilter,
    contentFilters,
    page,
    pageSize: PAGE_SIZE,
    fetchPage,
    toggleActive,
    updateOriginPlace,
    createProduct,
    updateProduct,
    publishProducts,
    setSaleMode,
    releaseOverride,
    publishDrafts,
    priceHistory,
    fetchOne,
    setPage,
    applyFilters,
  };
});
