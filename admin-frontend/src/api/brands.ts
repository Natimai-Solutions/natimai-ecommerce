import { http } from '@/boot/api';
import type { components } from '@app/api-types';

export type AdminBrand = components['schemas']['AdminBrand'];
export type AdminBrandList = components['schemas']['AdminBrandList'];
export type BrandWrite = components['schemas']['BrandWrite'];
export type AdminBrandHighlight = components['schemas']['AdminBrandHighlight'];
export type BrandHighlightWrite = components['schemas']['BrandHighlightWrite'];
export type BrandHighlightCandidate = components['schemas']['BrandHighlightCandidate'];
export type BrandShowcaseStatus = components['schemas']['BrandShowcaseStatus'];

/** How many brands with products on sale the shop shows, and why not the others. */
export async function getBrandShowcaseStatus(): Promise<BrandShowcaseStatus> {
  return http.get<BrandShowcaseStatus>('/admin/brands/showcase-status');
}

/** « Notre sélection » of a brand page, in its order (lot A). */
export async function getBrandHighlights(id: string): Promise<AdminBrandHighlight[]> {
  return http.get<AdminBrandHighlight[]>(`/admin/brands/${id}/highlights`);
}

/** Products on sale that can join the selection, the brand's own first. */
export async function searchHighlightCandidates(
  id: string,
  search: string,
): Promise<BrandHighlightCandidate[]> {
  return http.get<BrandHighlightCandidate[]>(`/admin/brands/${id}/highlight-candidates`, {
    params: { search },
  });
}

/** Replaces the whole selection (order included) in one call. */
export async function saveBrandHighlights(
  id: string,
  items: BrandHighlightWrite[],
): Promise<AdminBrandHighlight[]> {
  return http.put<AdminBrandHighlight[]>(`/admin/brands/${id}/highlights`, {
    items,
  });
}

/** Les fiches marque, celles à valider d'abord (lot BR). */
export async function listBrands(params: {
  q?: string | null;
  to_validate?: boolean;
}): Promise<AdminBrandList> {
  return http.get<AdminBrandList>('/admin/brands', { params });
}

export async function saveBrand(body: BrandWrite, id?: string): Promise<AdminBrand> {
  return http.save<AdminBrand>('/admin/brands', body, id);
}

/** `id` devient une graphie de `targetId` : produits et alias passent sur elle. */
export async function mergeBrand(id: string, targetId: string): Promise<AdminBrand> {
  return http.post<AdminBrand>(`/admin/brands/${id}/merge`, {
    target_id: targetId,
  });
}

export async function deleteBrand(id: string): Promise<void> {
  await http.delete(`/admin/brands/${id}`);
}

/** Rattache tout de suite les produits sans marque (le worker le fait chaque heure). */
export async function linkBrands(): Promise<number> {
  const data = await http.post<{ linked: number }>('/admin/brands/link');
  return data.linked;
}
