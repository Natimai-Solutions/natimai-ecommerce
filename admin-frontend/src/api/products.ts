import type { components } from '@app/api-types';
import type { Page } from '@app/api-client';
import { http } from '@/boot/api';

// `supplier_place_id` / `overridden_fields` are served by the backend (inherited
// from ProductBase) but the generated OpenAPI schema may lag — declare locally.
export type ProductPublic = components['schemas']['ProductPublic'] & {
  id: string;
  supplier_place_id?: string | null;
  overridden_fields?: string[] | null;
  /** Stock entrepôt (ligne Inventory) — servi par la liste, absent d'une création. */
  local_quantity?: string | null;
  parent_product_id?: string | null;
  /** Coût de revient HT, marge HT et taux de marque (admin uniquement). */
  unit_cost_cached?: string | null;
  margin_cached?: string | null;
  margin_pct_cached?: string | null;
  variant_options?: Record<string, string> | null;
  variants_count?: number;
};
type ProductsPublic = components['schemas']['ProductsPublic'];

/** Fields the admin product form can set (create or edit). */
export type ProductFormValues = Record<string, unknown>;

/** Une ligne du journal des prix (`ProductPriceEntryPublic`). */
export interface PriceHistoryEntry {
  id: string;
  product_id: string;
  old_price: string | null;
  new_price: string | null;
  /** Cause : product_write, nightly, currency_rate:EUR, system_setting:…, admin_inline… */
  reason: string;
  created_at: string;
}

export interface PublishResponse {
  published: number;
  already_published: number;
  missing: string[];
}

/** What a bulk change did: the rows changed, the ids not found. */
interface BulkResponse {
  updated: number;
  missing: string[];
}

/**
 * A page of the products list. `params` is a `URLSearchParams` so that a
 * repeated filter goes as `content=a&content=b`, which the API client would
 * otherwise send as `content[]=…`.
 */
export async function listProducts(params: URLSearchParams): Promise<Page<ProductPublic>> {
  const page = await http.get<ProductsPublic>('/product/', { params });
  const data = (page.data ?? []) as ProductPublic[];
  return { data, count: page.count ?? data.length };
}

/** One product as the list serves it (to open its form from a link). */
export async function getProduct(id: string): Promise<ProductPublic> {
  return http.get<ProductPublic>(`/product/${id}`);
}

/** Shows or hides a product (the list's switch). */
export async function setProductActive(id: string, active: boolean): Promise<void> {
  await http.put(`/product/${id}`, { is_admin_active: active });
}

/** The place the supplier ships the product from (the list's origin column). */
export async function setProductOrigin(id: string, placeId: string | null): Promise<void> {
  await http.put(`/product/${id}`, { supplier_place_id: placeId });
}

/** Creates a manual product (`POST /admin/products`). */
export async function createAdminProduct(payload: ProductFormValues): Promise<ProductPublic> {
  return http.post<ProductPublic>('/admin/products', payload);
}

/** Updates a product; edited fields are locked against the supplier sync. */
export async function updateAdminProduct(id: string, changed: ProductFormValues): Promise<void> {
  await http.put(`/admin/products/${id}`, changed);
}

/** Shows products as they stand without waiting for Icecat (or takes it back). */
export async function setProductsPublished(ids: string[], published: boolean): Promise<number> {
  const data = await http.post<BulkResponse>('/admin/products/publish', {
    product_ids: ids,
    published,
  });
  return data.updated;
}

/** Sells products on quote only, or directly again (lot C). */
export async function setProductsSaleMode(
  ids: string[],
  saleMode: 'direct' | 'quote',
): Promise<number> {
  const data = await http.post<BulkResponse>('/admin/products/sale-mode', {
    product_ids: ids,
    sale_mode: saleMode,
  });
  return data.updated;
}

/** Releases one field lock; returns the product. */
export async function releaseFieldLock(id: string, field: string): Promise<ProductPublic> {
  return http.delete<ProductPublic>(`/admin/products/${id}/overrides/${field}`);
}

/** Journal des prix d'un article, du plus récent au plus ancien. */
export async function getPriceHistory(id: string): Promise<PriceHistoryEntry[]> {
  return http.get<PriceHistoryEntry[]>(`/admin/products/${id}/price-history`);
}

/** Sortir des brouillons ; la vitrine applique ensuite ses conditions habituelles. */
export async function publishDraftProducts(ids: string[]): Promise<PublishResponse> {
  return http.post<PublishResponse>('/admin/products/publish-drafts', { product_ids: ids });
}
