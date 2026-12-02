import { api } from '@/boot/api';
import type { components } from '@app/api-types';

/** A configuration on a card (lot D1). */
export type PackSummary = components['schemas']['PackSummaryPublic'];
/** The configuration page: its components, with quantities and options. */
export type PackPage = components['schemas']['PackPagePublic'];

/** Published configurations — of a brand, containing a product, or among
 *  `ids` (in that order: the configurations a blog article cites). */
export async function listPacks(
  params: { brand_id?: string; product_id?: string; limit?: number; ids?: string[] } = {},
): Promise<PackSummary[]> {
  const { data } = await api.get<PackSummary[]>('/packs', {
    params,
    paramsSerializer: { indexes: null },
  });
  return data;
}

/** A published configuration by its address (`/configuration/<slug>`). */
export async function getPackPage(slug: string): Promise<PackPage> {
  const { data } = await api.get<PackPage>(`/packs/page/${encodeURIComponent(slug)}`);
  return data;
}

export type PackCartCheck = components['schemas']['CartCheckResponse'];

/** The configurations a cart holds whole and their discount (an estimate;
 * the checkout computes the real one). Works for a visitor's cart too. */
export async function checkCartPacks(
  items: { product_id: string; quantity: number; import_service_level?: string | null }[],
): Promise<PackCartCheck> {
  const { data } = await api.post<PackCartCheck>('/packs/cart-check', { items });
  return data;
}
