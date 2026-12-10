import type { components } from '@app/api-types';
import { http } from '@/boot/api';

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
  return http.post<ProductSearchResponse>('/product/search', req);
}

type ProductSuggestResponse = components['schemas']['ProductSuggestResponse'];

/** A few matches for the search field, as the visitor types. */
export async function suggestProducts(q: string, limit = 6): Promise<ProductSuggestResponse> {
  return http.get<ProductSuggestResponse>('/product/suggest', {
    params: { q, limit },
  });
}

export async function getCategories(): Promise<{ data: CategoryPublic[]; count: number }> {
  return http.get<{ data: CategoryPublic[]; count: number }>('/category/');
}

/** Available spec facets (CPU, RAM…) with value counts for a category. */
export async function getCategorySpecFacets(
  categoryId: string,
): Promise<CategorySpecFacetsResponse> {
  return http.get<CategorySpecFacetsResponse>(`/product/categories/${categoryId}/spec-facets`);
}

/** Products the admin put forward (« vedette »), in their display order. */
export async function getFeaturedProducts(limit = 8): Promise<ProductPublic[]> {
  return http.list<ProductPublic>('/product/featured', { params: { limit } });
}

/** Most viewed products over the last `days` days. */
export async function getPopularProducts(limit = 8, days = 30): Promise<ProductPublic[]> {
  return http.list<ProductPublic>('/product/popular', { params: { limit, days } });
}

/**
 * Count one view of a product page. Fire-and-forget: a failure must never
 * reach the customer, the counter is a marketing signal, not a feature.
 */
export async function trackProductView(productId: string): Promise<void> {
  try {
    await http.post(`/product/${productId}/view`);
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
  return http.get<ProductVariantsResponse>(`/product/${productId}/variants`);
}

export async function getProductById(productId: string): Promise<ProductPublic> {
  return http.get<ProductPublic>(`/product/${productId}`);
}

export async function getProductShippingModes(
  productId: string,
): Promise<ProductShippingModesResponse> {
  return http.get<ProductShippingModesResponse>(`/product/${productId}/shipping-modes`);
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
  return http.get<ProductOffersResponse>(`/product/${productId}/offers`);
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
  return http.get<ProductKeySpecsResponse>(`/product/${productId}/key-specs`);
}

export type ProductVariantSpecsResponse = components['schemas']['ProductVariantSpecsResponse'];

/** Characteristics once a variant is picked: its tiles (the parent's, its own
 * values in place) and what it changes in the parent's table. */
export async function getProductVariantSpecs(
  productId: string,
  variantId: string,
): Promise<ProductVariantSpecsResponse> {
  return http.get<ProductVariantSpecsResponse>(`/product/${productId}/variants/${variantId}/specs`);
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
  return http.get<RelatedProductsResponse>(`/product/${productId}/related`, {
    params: { limit },
  });
}

/** Accessories for the products of the cart (the cart itself excluded). */
export async function getRelatedToProducts(
  productIds: string[],
  limit = 8,
): Promise<RelatedProductsResponse> {
  return http.post<RelatedProductsResponse>('/product/related-to', {
    product_ids: productIds,
    limit,
  });
}

export type CompareRow = components['schemas']['CompareRow'];
export type ProductCompareResponse = components['schemas']['ProductCompareResponse'];

/** Side-by-side specs of the shortlist (R8 / confort); stale ids are ignored. */
export async function compareProducts(ids: string[]): Promise<ProductCompareResponse> {
  return http.get<ProductCompareResponse>('/product/compare', {
    params: { ids },
    paramsSerializer: { indexes: null },
  });
}

/** Les produits d'une liste tenue par le navigateur (vus récemment), dans
 *  son ordre ; un produit retiré de la vente est omis. */
export async function getProductsByIds(ids: string[]): Promise<ProductPublic[]> {
  if (!ids.length) return [];
  return http.get<ProductPublic[]>('/product/by-ids', {
    params: { ids },
    paramsSerializer: { indexes: null },
  });
}

type CategorySitemapEntry = components['schemas']['CategorySitemapEntry'];

/** The category pages that list products (`GET /category/sitemap`). */
export async function getCategoryPages(): Promise<CategorySitemapEntry[]> {
  return http.get<CategorySitemapEntry[]>('/category/sitemap');
}
