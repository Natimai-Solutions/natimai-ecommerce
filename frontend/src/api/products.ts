import type { components } from '@app/api-types';
import { api } from '@/boot/api';

type ProductSearchRequest = components['schemas']['ProductSearchRequest'];
type ProductSearchResponse = components['schemas']['ProductSearchResponse'];
// `display_name` / `title` (A17) are served by the backend but the generated
// schema may lag — declare them locally. Always render `title`: it is the
// admin's storefront title, falling back to the supplier name.
export type CategoryPublic = components['schemas']['CategoryPublic'] & {
  display_name?: string | null;
  title?: string;
};
type ProductPublic = components['schemas']['ProductPublic'];

export { sellableQuantity } from '@/utils/availability';
type CategorySpecFacetsResponse = components['schemas']['CategorySpecFacetsResponse'];

export interface ShippingModePricePublic {
  route_id: string;
  service_level: string | null;
  customer_label: string | null;
  freight: string;
  sale_price: string;
  /** Prix habituel du client quand une promotion le baisse (barré). */
  regular_price?: string | null;
  eta_days: number | null;
  carbon_footprint_kg_co2e: number | null;
}

export interface ProductShippingModesResponse {
  product_id: string;
  shipping_modes: ShippingModePricePublic[];
  default_mode: string | null;
  /** Local stock covers one unit: no import transit, each mode's eta is 0. */
  from_local_stock?: boolean;
}

export async function searchProducts(req: ProductSearchRequest): Promise<ProductSearchResponse> {
  const { data } = await api.post<ProductSearchResponse>('/product/search', req);
  return data;
}

type ProductSuggestResponse = components['schemas']['ProductSuggestResponse'];

/** A few matches for the search field, as the visitor types. */
export async function suggestProducts(q: string, limit = 6): Promise<ProductSuggestResponse> {
  const { data } = await api.get<ProductSuggestResponse>('/product/suggest', {
    params: { q, limit },
  });
  return data;
}

export async function getCategories(): Promise<{ data: CategoryPublic[]; count: number }> {
  const { data } = await api.get<{ data: CategoryPublic[]; count: number }>('/category/');
  return data;
}

/** Available spec facets (CPU, RAM…) with value counts for a category. */
export async function getCategorySpecFacets(
  categoryId: string,
): Promise<CategorySpecFacetsResponse> {
  const { data } = await api.get<CategorySpecFacetsResponse>(
    `/product/categories/${categoryId}/spec-facets`,
  );
  return data;
}

type ProductsPublic = components['schemas']['ProductsPublic'];

/** Products the admin put forward (« vedette »), in their display order. */
export async function getFeaturedProducts(limit = 8): Promise<ProductPublic[]> {
  const { data } = await api.get<ProductsPublic>('/product/featured', { params: { limit } });
  return data.data ?? [];
}

/** Most viewed products over the last `days` days. */
export async function getPopularProducts(limit = 8, days = 30): Promise<ProductPublic[]> {
  const { data } = await api.get<ProductsPublic>('/product/popular', {
    params: { limit, days },
  });
  return data.data ?? [];
}

/**
 * Count one view of a product page. Fire-and-forget: a failure must never
 * reach the customer, the counter is a marketing signal, not a feature.
 */
export async function trackProductView(productId: string): Promise<void> {
  try {
    await api.post(`/product/${productId}/view`);
  } catch {
    // ignored on purpose
  }
}

export interface ProductVariantsResponse {
  parent_id: string;
  /** Option names in selector order (« Taille », « Couleur »…). */
  axes: string[];
  /**
   * The selectors, from the options referential: for each axis its label in
   * the visitor's language and its values in order (``value`` is the text the
   * variants carry, ``label`` the one shown, ``swatch`` a colour).
   */
  options?: VariantAxis[];
  variants: ProductPublic[];
}

export interface VariantAxis {
  key: string;
  label: string;
  is_color?: boolean;
  values: { value: string; label: string; swatch?: string | null }[];
}

/** Active variants of a parent product, with price and sellable stock. */
export async function getProductVariants(productId: string): Promise<ProductVariantsResponse> {
  const { data } = await api.get<ProductVariantsResponse>(`/product/${productId}/variants`);
  return data;
}

export async function getProductById(productId: string): Promise<ProductPublic> {
  const { data } = await api.get<ProductPublic>(`/product/${productId}`);
  return data;
}

export async function getProductShippingModes(
  productId: string,
): Promise<ProductShippingModesResponse> {
  const { data } = await api.get<ProductShippingModesResponse>(
    `/product/${productId}/shipping-modes`,
  );
  return data;
}

// --- Autres offres (même produit physique chez plusieurs fournisseurs) -----

export interface ProductOfferPublic {
  product_id: string;
  name: string;
  is_current: boolean;
  supplier_name: string | null;
  supplier_label: string | null;
  is_domestic: boolean;
  pricing_mode: 'import' | 'domestic' | 'fixed';
  sale_price: string;
  supplier_quantity: string;
  local_quantity: string;
  available_quantity: string;
  in_stock: boolean;
  image_url: string | null;
}

export interface ProductOffersResponse {
  product_id: string;
  identity_key: string | null;
  offers: ProductOfferPublic[];
  cheapest_product_id: string | null;
}

/** Toutes les offres du même article (code-barres, sinon marque + réf fabricant). */
export async function getProductOffers(productId: string): Promise<ProductOffersResponse> {
  const { data } = await api.get<ProductOffersResponse>(`/product/${productId}/offers`);
  return data;
}

// --- Caractéristiques clés (tuiles de la fiche produit) --------------------

export interface ProductKeySpec {
  key: string;
  label: string;
  value: string;
}

export interface ProductKeySpecsResponse {
  product_id: string;
  specs: ProductKeySpec[];
}

/** Jusqu'à quatre tuiles (processeur, mémoire…), dans l'ordre choisi en admin. */
export async function getProductKeySpecs(productId: string): Promise<ProductKeySpecsResponse> {
  const { data } = await api.get<ProductKeySpecsResponse>(`/product/${productId}/key-specs`);
  return data;
}

export type ProductVariantSpecsResponse = components['schemas']['ProductVariantSpecsResponse'];

/** Characteristics once a variant is picked: its tiles (the parent's, its own
 * values in place) and what it changes in the parent's table. */
export async function getProductVariantSpecs(
  productId: string,
  variantId: string,
): Promise<ProductVariantSpecsResponse> {
  const { data } = await api.get<ProductVariantSpecsResponse>(
    `/product/${productId}/variants/${variantId}/specs`,
  );
  return data;
}

/** « Complétez votre équipement » (R9 / T7): accessories and alternatives of a product. */
export interface RelatedProductsResponse {
  accessories: ProductPublic[];
  alternatives: ProductPublic[];
}

export async function getRelatedProducts(
  productId: string,
  limit = 8,
): Promise<RelatedProductsResponse> {
  const { data } = await api.get<RelatedProductsResponse>(`/product/${productId}/related`, {
    params: { limit },
  });
  return data;
}

/** Accessories for the products of the cart (the cart itself excluded). */
export async function getRelatedToProducts(
  productIds: string[],
  limit = 8,
): Promise<RelatedProductsResponse> {
  const { data } = await api.post<RelatedProductsResponse>('/product/related-to', {
    product_ids: productIds,
    limit,
  });
  return data;
}

export type CompareRow = components['schemas']['CompareRow'];
export type ProductCompareResponse = components['schemas']['ProductCompareResponse'];

/** Side-by-side specs of the shortlist (R8 / confort); stale ids are ignored. */
export async function compareProducts(ids: string[]): Promise<ProductCompareResponse> {
  const { data } = await api.get<ProductCompareResponse>('/product/compare', {
    params: { ids },
    paramsSerializer: { indexes: null },
  });
  return data;
}

/** Les produits d'une liste tenue par le navigateur (vus récemment), dans
 *  son ordre ; un produit retiré de la vente est omis. */
export async function getProductsByIds(ids: string[]): Promise<ProductPublic[]> {
  if (!ids.length) return [];
  const { data } = await api.get<ProductPublic[]>('/product/by-ids', {
    params: { ids },
    paramsSerializer: { indexes: null },
  });
  return data;
}

type CategorySitemapEntry = components['schemas']['CategorySitemapEntry'];

/** The category pages that list products (`GET /category/sitemap`). */
export async function getCategoryPages(): Promise<CategorySitemapEntry[]> {
  const { data } = await api.get<CategorySitemapEntry[]>('/category/sitemap');
  return data;
}
