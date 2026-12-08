import { defineStore } from 'pinia';
import { ref } from 'vue';
import type { components } from '@app/api-types';

import { getBrandPage, type BrandPageFull } from '@/api/brands';
import { accessToken } from '@/boot/api';
import { searchProducts } from '@/api/products';
import { accountKey } from '@/utils/accountKey';
import { apiErrorMessage } from '@/utils/errors';

type ProductPublic = components['schemas']['ProductPublic'];

/** Produits montrés sur la page d'une marque, les plus récents d'abord. */
export const BRAND_PAGE_PRODUCTS = 24;

/**
 * La page d'une marque (lot BR), dans un store pour que le rendu serveur la
 * transmette au navigateur (comme la fiche produit) : pas de second appel ni
 * de décalage d'hydratation sur une page faite pour le référencement.
 */
export const useBrandPageStore = defineStore('brandPage', () => {
  const brand = ref<BrandPageFull | null>(null);
  const products = ref<ProductPublic[]>([]);
  /** Entries listed (variants grouped under their product), not raw rows. */
  const total = ref(0);
  /** `not_found`, sinon le message de l'erreur. */
  const error = ref<string | null>(null);
  const loading = ref(true);
  /**
   * `slug|locale|audience`: the description is translated (review of PR 204)
   * and the products of « Notre sélection » and of the grid carry the prices
   * of whoever asks. The server render is always anonymous, so a customer
   * arriving signed in, or signing in / out, gets the page again with their
   * own prices (as the homepage does).
   */
  const loadedKey = ref<string | null>(null);
  let latest = 0;

  async function load(slug: string, locale: string): Promise<void> {
    // Whose prices: another account signed in without signing out first
    // changes the key too.
    const audience = accountKey(accessToken.value);
    const key = `${slug}|${locale}|${audience}`;
    if (loadedKey.value === key && !loading.value && brand.value) return;
    const call = ++latest;
    loading.value = true;
    error.value = null;
    // Another brand: never show the previous one (logo, texts, products)
    // while this one loads. The same brand reloading for another language or
    // customer keeps its page on screen.
    // `loadedKey` (not a local variable) travels with the server render.
    if (brand.value && loadedKey.value?.split('|')[0] !== slug) {
      brand.value = null;
      products.value = [];
      total.value = 0;
      loadedKey.value = null;
    }
    try {
      const found = await getBrandPage(slug);
      const result = await searchProducts({
        brand_id: found.id,
        limit: BRAND_PAGE_PRODUCTS,
        offset: 0,
        sort: 'newest',
        group_offers: true,
        // The page shows no filter: the facets' four aggregate queries are
        // skipped.
        with_facets: false,
      });
      if (call !== latest) return;
      brand.value = found;
      products.value = result.data ?? [];
      total.value = result.count ?? 0;
      loadedKey.value = key;
    } catch (e) {
      if (call !== latest) return;
      brand.value = null;
      products.value = [];
      total.value = 0;
      loadedKey.value = null;
      const status = (e as { response?: { status?: number } }).response?.status;
      error.value = status === 404 ? 'not_found' : (apiErrorMessage(e) ?? 'unknown');
    } finally {
      if (call === latest) loading.value = false;
    }
  }

  return { brand, products, total, error, loading, loadedKey, load };
});
