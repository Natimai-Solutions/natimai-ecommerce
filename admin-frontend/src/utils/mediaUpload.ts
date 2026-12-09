/**
 * Pure helpers behind the drag and drop / paste upload of the media library
 * (01/12/2026): which files to send, which to refuse before the upload (with
 * the reason, translated by the caller), and the state of the upload queue.
 *
 * The limits mirror the API's (`ACCEPTED_FORMATS`, `MEDIA_MAX_UPLOAD_BYTES`
 * and `MAX_PIXELS` of `app/features/media`): the server stays the judge, the
 * check here only spares a pointless upload and says why at once.
 */

/** The image types the API accepts (re-encoded in WebP server-side). */
export const MEDIA_ACCEPTED_TYPES = ['image/jpeg', 'image/png', 'image/webp', 'image/avif'] as const;
/** The `accept` attribute of a file input. */
export const MEDIA_ACCEPT = MEDIA_ACCEPTED_TYPES.join(',');
/** Same cap as the API (`MEDIA_MAX_UPLOAD_BYTES`, 8 MB). */
export const MEDIA_MAX_UPLOAD_BYTES = 8 * 1024 * 1024;
/** Same cap as the API (`MAX_PIXELS` of `app/features/media/service.py`). */
export const MEDIA_MAX_PIXELS = 40_000_000;

const EXTENSION_TYPES: Record<string, (typeof MEDIA_ACCEPTED_TYPES)[number]> = {
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  png: 'image/png',
  webp: 'image/webp',
  avif: 'image/avif',
};

/** What a file input, a drop or a paste hands over. */
export interface FileLike {
  name: string;
  type: string;
  size: number;
}

/** The pixel dimensions of an image, as the browser decoded them. */
export interface ImageSize {
  width: number;
  height: number;
}

/** Why a file is not sent; `key` is an i18n key of the admin, `params` its values. */
export interface FileProblem {
  key:
    | 'media.file_bad_type'
    | 'media.file_too_large'
    | 'media.file_empty'
    | 'media.file_no_room'
    | 'media.file_too_many_pixels';
  params: Record<string, string | number>;
}

/** Megabytes with one decimal at most, for the messages (8388608 → 8). */
export function megabytes(bytes: number): number {
  return Math.round((bytes / (1024 * 1024)) * 10) / 10;
}

/**
 * The file's image type: its MIME type, or, when the browser gives none (a
 * file dragged from some applications), the one its extension implies.
 */
export function imageTypeOf(file: FileLike): string {
  const type = file.type.trim().toLowerCase();
  if (type) return type === 'image/jpg' ? 'image/jpeg' : type;
  const ext = file.name.split('.').pop()?.toLowerCase() ?? '';
  return EXTENSION_TYPES[ext] ?? '';
}

/**
 * Null when an image of `size` fits the API's pixel cap, else the reason it
 * is refused. An image whose dimensions the browser could not read (`null`,
 * or nonsense) is left to the server, which decodes it anyway.
 */
export function checkImagePixels(
  name: string,
  size: ImageSize | null | undefined,
  maxPixels: number = MEDIA_MAX_PIXELS,
): FileProblem | null {
  if (!size) return null;
  const { width, height } = size;
  if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0) {
    return null;
  }
  if (width * height <= maxPixels) return null;
  return {
    key: 'media.file_too_many_pixels',
    params: {
      name: name || '—',
      width,
      height,
      max: Math.round((maxPixels / 1_000_000) * 10) / 10,
    },
  };
}

/** Null when the file can be sent, else the reason it is refused. */
export function checkImageFile(
  file: FileLike,
  maxBytes: number = MEDIA_MAX_UPLOAD_BYTES,
  size?: ImageSize | null,
  maxPixels: number = MEDIA_MAX_PIXELS,
): FileProblem | null {
  const name = file.name || '—';
  if (!(MEDIA_ACCEPTED_TYPES as readonly string[]).includes(imageTypeOf(file))) {
    return { key: 'media.file_bad_type', params: { name } };
  }
  if (file.size <= 0) return { key: 'media.file_empty', params: { name } };
  if (file.size > maxBytes) {
    return {
      key: 'media.file_too_large',
      params: { name, size: megabytes(file.size), max: megabytes(maxBytes) },
    };
  }
  return checkImagePixels(name, size, maxPixels);
}

export type UploadStatus = 'waiting' | 'uploading' | 'done' | 'failed' | 'refused';

/** One line of the upload queue, shown with its progress. */
export interface UploadItem {
  id: number;
  name: string;
  status: UploadStatus;
  /** 0 to 1. */
  progress: number;
  /** Refused before the upload: the reason, translated by the caller. */
  problem?: FileProblem;
  /** Failed during the upload: the (already translated) API error. */
  error?: string;
  /** The media asset created, once done. */
  assetId?: string;
}

/**
 * The alt text sent with an upload: a typed alt describes one image, so it
 * goes only when a single file is accepted (several share none).
 */
export function altForUpload(acceptedCount: number, alt: string | null | undefined): string | null {
  return acceptedCount === 1 ? (alt ?? null) : null;
}

/**
 * The queue of a drop: every file gets a line; the valid ones wait for their
 * upload, the others are refused with their reason. `room` caps how many can
 * still be added (the gallery's free slots, 1 for a single image slot): the
 * valid files beyond it are refused too. `sizes` (aligned with `files`) are
 * the dimensions the browser read, checked against the pixel cap; a missing
 * one leaves that file to the server.
 */
export function planUploads<F extends FileLike>(
  files: readonly F[],
  options: {
    room?: number;
    maxBytes?: number;
    maxPixels?: number;
    firstId?: number;
    sizes?: readonly (ImageSize | null | undefined)[];
  } = {},
): { items: UploadItem[]; accepted: { item: UploadItem; file: F }[] } {
  const room = options.room ?? Number.POSITIVE_INFINITY;
  let id = options.firstId ?? 1;
  const items: UploadItem[] = [];
  const accepted: { item: UploadItem; file: F }[] = [];
  for (const [index, file] of files.entries()) {
    const item: UploadItem = { id: id++, name: file.name || '—', status: 'waiting', progress: 0 };
    const problem = checkImageFile(
      file,
      options.maxBytes,
      options.sizes?.[index],
      options.maxPixels,
    );
    if (problem) {
      item.status = 'refused';
      item.problem = problem;
    } else if (accepted.length >= room) {
      item.status = 'refused';
      item.problem = { key: 'media.file_no_room', params: { name: item.name } };
    } else {
      accepted.push({ item, file });
    }
    items.push(item);
  }
  return { items, accepted };
}

/** Progress of an upload from axios' `loaded` / `total` (0 to 1, never NaN). */
export function progressRatio(loaded: number, total: number | undefined): number {
  if (!total || total <= 0) return 0;
  return Math.min(1, Math.max(0, loaded / total));
}

/** Counts of a queue: what is finished, what failed, what is left. */
export function queueSummary(items: readonly UploadItem[]): {
  total: number;
  done: number;
  failed: number;
  pending: number;
} {
  let done = 0;
  let failed = 0;
  let pending = 0;
  for (const item of items) {
    if (item.status === 'done') done += 1;
    else if (item.status === 'failed' || item.status === 'refused') failed += 1;
    else pending += 1;
  }
  return { total: items.length, done, failed, pending };
}

/** The asset uploaded last (the one the library selects), if any. */
export function lastUploadedId(items: readonly UploadItem[]): string | null {
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const item = items[i];
    if (item?.status === 'done' && item.assetId) return item.assetId;
  }
  return null;
}

/** Whether a drag carries files (and not a text or a link being moved). */
export function dragHasFiles(types: readonly string[] | null | undefined): boolean {
  return !!types && Array.from(types).includes('Files');
}

/** The image files of a paste (Ctrl+V of a screenshot or a copied image). */
export function imageFilesOf(
  items: ArrayLike<{ kind: string; type: string; getAsFile(): File | null }> | null | undefined,
): File[] {
  if (!items) return [];
  const files: File[] = [];
  for (let i = 0; i < items.length; i += 1) {
    const item = items[i];
    if (item?.kind !== 'file' || !item.type.startsWith('image/')) continue;
    const file = item.getAsFile();
    if (file) files.push(file);
  }
  return files;
}
