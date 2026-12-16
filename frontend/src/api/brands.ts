import { http } from '@/boot/api';
import type { components } from '@app/api-types';

export type BrandPage = components['schemas']['BrandPagePublic'];
/** The brand page itself: long text, banner and recommended models (lot A). */
export type BrandPageFull = components['schemas']['BrandPageFull'];
export type BrandHighlight = components['schemas']['BrandHighlightPublic'];

/** Une marque validée par son adresse (`/marque/<slug>`). */
export async function getBrandPage(slug: string): Promise<BrandPageFull> {
  return http.get<BrandPageFull>(`/brands/page/${encodeURIComponent(slug)}`);
}

/** Les marques à logo qui ont des produits en vente (bande de l'accueil). */
export async function getBrandShowcase(limit = 24): Promise<BrandPage[]> {
  return http.get<BrandPage[]>('/brands/showcase', { params: { limit } });
}

/** Every brand the shop lists (`/marques`): validated, with products on sale, by name. */
export async function getBrandDirectory(): Promise<BrandPage[]> {
  return http.get<BrandPage[]>('/brands/directory');
}
