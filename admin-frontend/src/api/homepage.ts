import { http } from '@/boot/api';
import type { components } from '@app/api-types';

export type HomepageBlock = components['schemas']['HomepageSectionPublic'];
export type HomepageBlockWrite = components['schemas']['HomepageBlockWrite'];

export async function listHomepageBlocks(): Promise<HomepageBlock[]> {
  return http.get<HomepageBlock[]>('/admin/homepage-blocks');
}

export async function createHomepageBlock(payload: HomepageBlockWrite): Promise<HomepageBlock> {
  return http.post<HomepageBlock>('/admin/homepage-blocks', payload);
}

export async function saveHomepageBlock(
  id: string,
  payload: HomepageBlockWrite,
): Promise<HomepageBlock> {
  return http.put<HomepageBlock>(`/admin/homepage-blocks/${id}`, payload);
}

export async function deleteHomepageBlock(id: string): Promise<void> {
  await http.delete(`/admin/homepage-blocks/${id}`);
}

/** The whole page order in one call (refused with 409 if the page changed). */
export async function reorderHomepageBlocks(ids: string[]): Promise<HomepageBlock[]> {
  return http.put<HomepageBlock[]>('/admin/homepage-blocks/order', { ids });
}

export type HomepageSeo = components['schemas']['HomepageSeoPublic'];
export type PreviewLink = components['schemas']['PreviewLink'];

/** Titre et description de l'accueil pour les moteurs (lot A4). */
export async function getHomepageSeo(): Promise<HomepageSeo> {
  return http.get<HomepageSeo>('/admin/homepage/seo');
}

export async function saveHomepageSeo(payload: HomepageSeo): Promise<HomepageSeo> {
  return http.put<HomepageSeo>('/admin/homepage/seo', payload);
}

/** Un jeton d'aperçu de 15 minutes et l'adresse de la vitrine. */
export async function createPreviewLink(): Promise<PreviewLink> {
  return http.post<PreviewLink>('/admin/homepage/preview-token');
}

/** L'adresse de l'aperçu : le jeton va dans le fragment (`#…`), que le
 *  navigateur n'envoie jamais au serveur. */
export function previewUrl(
  link: PreviewLink,
  options: { at?: string | null; customer?: boolean; priceGroupId?: string | null },
): string {
  const params = new URLSearchParams({ apercu: link.token });
  if (options.at) params.set('date', options.at);
  if (options.customer) {
    params.set('public', 'client');
    if (options.priceGroupId) params.set('groupe', options.priceGroupId);
  }
  return `${link.storefront_url}/#${params.toString()}`;
}
