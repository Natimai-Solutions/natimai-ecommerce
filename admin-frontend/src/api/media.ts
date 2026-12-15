import { labels } from '@/i18n/global';
import { http } from '@/boot/api';
import type { components } from '@app/api-types';

export type MediaAsset = components['schemas']['MediaAssetPublic'];

/** Usage d'une image : filtre la médiathèque selon l'écran qui l'ouvre. */
export type MediaKind =
  'homepage' | 'product' | 'category' | 'page' | 'blog' | 'branding' | 'other';

/** The kinds the blog's editorial roles reach (`EDITORIAL_MEDIA_KINDS` of the API). */
export const EDITORIAL_MEDIA_KINDS: readonly MediaKind[] = ['blog', 'page'];

export const MEDIA_KIND_LABELS: Record<MediaKind, string> = labels({
  homepage: 'api.media_kind.homepage',
  product: 'api.media_kind.product',
  category: 'api.media_kind.category',
  page: 'api.media_kind.page',
  blog: 'api.media_kind.blog',
  branding: 'api.media_kind.branding',
  other: 'api.media_kind.other',
});

/** The library's orders: newest first (default), oldest, heaviest, by name. */
export type MediaSort = 'newest' | 'oldest' | 'largest' | 'name';

export interface MediaQuery {
  kind?: MediaKind | null;
  /** Searched in the file name and the alternative texts (every language). */
  q?: string;
  /** Only the images nothing uses. */
  unused?: boolean;
  /** Uploaded since (ISO date-time). */
  since?: string | null;
  sort?: MediaSort;
  limit?: number;
  /** Images to pass over (the ones already shown). */
  skip?: number;
}

export interface MediaPage {
  data: MediaAsset[];
  /** How many images match, all pages together. */
  count: number;
}

export async function listMedia(query: MediaQuery = {}): Promise<MediaPage> {
  const params: Record<string, string | number | boolean> = { limit: query.limit ?? 60 };
  if (query.kind) params.kind = query.kind;
  if (query.q?.trim()) params.q = query.q.trim();
  if (query.unused) params.unused = true;
  if (query.since) params.since = query.since;
  if (query.sort) params.sort = query.sort;
  if (query.skip) params.skip = query.skip;
  return http.get<MediaPage>('/admin/media', { params });
}

/** One place an image is used: `kind` is translated by the back office. */
export interface MediaUse {
  kind: 'homepage' | 'brand' | 'pack' | 'product' | 'category' | 'page' | 'blog';
  name?: string | null;
  count: number;
}

export async function getMediaUses(id: string): Promise<MediaUse[]> {
  return http.get<MediaUse[]>(`/admin/media/${id}/uses`);
}

/** Deletes several images; those still in use are kept and listed. */
export async function deleteManyMedia(
  ids: string[],
): Promise<{ deleted: string[]; in_use: { id: string; uses: MediaUse[] }[] }> {
  return http.post<{
    deleted: string[];
    in_use: { id: string; uses: MediaUse[] }[];
  }>('/admin/media/delete', { ids });
}

/** Téléverse une image : le serveur la scanne, la ré-encode en WebP et
 * renvoie ses URL (la plus grande dans `url`, toutes dans `srcset`). */
export async function uploadMedia(
  file: File,
  kind: MediaKind,
  alt?: string | null,
  onProgress?: (loaded: number, total: number | undefined) => void,
): Promise<MediaAsset> {
  const form = new FormData();
  form.append('file', file);
  form.append('kind', kind);
  if (alt) form.append('alt', alt);
  return http.post<MediaAsset>('/admin/media', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
    ...(onProgress ? { onUploadProgress: (e) => onProgress(e.loaded, e.total) } : {}),
  });
}

export async function getMedia(id: string): Promise<MediaAsset> {
  return http.get<MediaAsset>(`/admin/media/${id}`);
}

export async function updateMedia(
  id: string,
  payload: {
    alt?: string | null;
    kind?: MediaKind;
    /** Per-language texts: `{ en: { alt } }` (lot 6, step 3). */
    translations?: Record<string, Record<string, string | null>>;
  },
): Promise<MediaAsset> {
  return http.patch<MediaAsset>(`/admin/media/${id}`, payload);
}

export async function deleteMedia(id: string): Promise<void> {
  await http.delete(`/admin/media/${id}`);
}
