import { computed, onBeforeUnmount, onMounted, ref, type Ref } from 'vue';
import { useI18n } from 'vue-i18n';

import { extractApiError } from '@/api/errors';
import { uploadMedia, type MediaAsset, type MediaKind } from '@/api/media';
import {
  altForUpload,
  checkImageFile,
  dragHasFiles,
  imageFilesOf,
  planUploads,
  progressRatio,
  queueSummary,
  type FileProblem,
  type ImageSize,
  type UploadItem,
} from '@/utils/mediaUpload';

/**
 * The pixel dimensions of an image file, read by the browser (an `Image` on an
 * object URL, released afterwards), or null when it cannot read them: the
 * file is then left to the server, which stays the judge.
 */
export function readImageSize(file: Blob): Promise<ImageSize | null> {
  if (typeof Image === 'undefined' || typeof URL?.createObjectURL !== 'function') {
    return Promise.resolve(null);
  }
  return new Promise((resolve) => {
    let url: string;
    try {
      url = URL.createObjectURL(file);
    } catch {
      resolve(null);
      return;
    }
    const image = new Image();
    const finish = (size: ImageSize | null) => {
      image.onload = null;
      image.onerror = null;
      URL.revokeObjectURL(url);
      resolve(size);
    };
    image.onload = () =>
      finish(
        image.naturalWidth > 0 && image.naturalHeight > 0
          ? { width: image.naturalWidth, height: image.naturalHeight }
          : null,
      );
    image.onerror = () => finish(null);
    image.src = url;
  });
}

/**
 * The upload queue of a drop, a paste or a multiple file input (01/12/2026):
 * files are checked (type, size, pixel count, room left) before anything is
 * sent, then
 * uploaded one after the other with their progress. `announcement` is the
 * text of an `aria-live` region, so a screen reader follows the upload.
 */
export function useMediaUpload(kind: Ref<MediaKind> | (() => MediaKind)) {
  const { t } = useI18n();
  const items = ref<UploadItem[]>([]);
  const busy = ref(false);
  const announcement = ref('');
  /** Whether the last upload attached the alt text given to an asset. */
  const altSent = ref(false);
  let nextId = 1;

  const summary = computed(() => queueSummary(items.value));

  function problemText(problem: FileProblem): string {
    return t(problem.key, problem.params);
  }

  /** The reason a line failed, translated (refused before, or failed during the upload). */
  function itemError(item: UploadItem): string | null {
    if (item.problem) return problemText(item.problem);
    return item.error ?? null;
  }

  function currentKind(): MediaKind {
    return typeof kind === 'function' ? kind() : kind.value;
  }

  /**
   * Checks and uploads `files`, keeping at most `room` of them; resolves with
   * the assets created, in the order of the files.
   */
  async function upload(
    files: readonly File[],
    options: { room?: number; alt?: string | null } = {},
  ): Promise<MediaAsset[]> {
    if (!files.length || busy.value) return [];
    altSent.value = false;
    busy.value = true;
    let sizes: (ImageSize | null)[];
    try {
      // Only the files that pass the cheap checks are decoded for their size.
      sizes = await Promise.all(
        files.map((file) => (checkImageFile(file) ? Promise.resolve(null) : readImageSize(file))),
      );
    } finally {
      busy.value = false;
    }
    const plan = planUploads(files, {
      ...(options.room !== undefined ? { room: options.room } : {}),
      firstId: nextId,
      sizes,
    });
    nextId += plan.items.length;
    items.value = plan.items;
    const assets: MediaAsset[] = [];
    const alt = altForUpload(plan.accepted.length, options.alt);
    if (!plan.accepted.length) {
      announcement.value = plan.items.map((i) => itemError(i)).join(' ');
      return assets;
    }
    busy.value = true;
    try {
      for (const [index, { item: planned, file }] of plan.accepted.entries()) {
        const item = items.value.find((i) => i.id === planned.id) ?? planned;
        item.status = 'uploading';
        announcement.value = t('media.upload_progress', {
          n: index + 1,
          total: plan.accepted.length,
          name: item.name,
        });
        try {
          const asset = await uploadMedia(file, currentKind(), alt, (loaded, total) => {
            item.progress = progressRatio(loaded, total);
          });
          item.status = 'done';
          item.progress = 1;
          item.assetId = asset.id;
          assets.push(asset);
          if (alt) altSent.value = true;
        } catch (err) {
          item.status = 'failed';
          item.error = extractApiError(err) ?? t('media.upload_failed');
        }
      }
    } finally {
      busy.value = false;
    }
    const { done, failed } = summary.value;
    announcement.value = [
      t('media.upload_done', { n: done }, done),
      failed ? t('media.upload_some_failed', { n: failed }) : '',
    ]
      .filter(Boolean)
      .join(' ');
    return assets;
  }

  /** Clears the queue (the lines of finished uploads). */
  function reset() {
    if (busy.value) return;
    items.value = [];
  }

  return { items, busy, announcement, altSent, summary, upload, reset, itemError };
}

/**
 * Drag and drop of files on an element: `dragging` while files hover it (a
 * counter, since dragenter / dragleave also fire on its children), `onFiles`
 * on the drop. Drags of text or links are left to the browser.
 */
export function useFileDrop(onFiles: (files: File[]) => void, enabled: () => boolean = () => true) {
  const dragging = ref(false);
  let depth = 0;

  function accepts(event: DragEvent): boolean {
    return enabled() && dragHasFiles(event.dataTransfer?.types);
  }

  const handlers = {
    dragenter(event: DragEvent) {
      if (!accepts(event)) return;
      event.preventDefault();
      depth += 1;
      dragging.value = true;
    },
    dragover(event: DragEvent) {
      if (!accepts(event)) return;
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
    },
    dragleave(event: DragEvent) {
      if (!accepts(event)) return;
      depth = Math.max(0, depth - 1);
      if (depth === 0) dragging.value = false;
    },
    drop(event: DragEvent) {
      if (!accepts(event)) return;
      event.preventDefault();
      // A drop on a nested target is handled there only.
      event.stopPropagation();
      depth = 0;
      dragging.value = false;
      const files = Array.from(event.dataTransfer?.files ?? []);
      if (files.length) onFiles(files);
    },
  };

  return { dragging, handlers };
}

/**
 * Ctrl+V of an image anywhere while `active()` (the media library open):
 * the pasted image files go to `onFiles`; a paste of text is left alone.
 */
export function usePasteImages(onFiles: (files: File[]) => void, active: () => boolean) {
  function onPaste(event: ClipboardEvent) {
    if (!active()) return;
    // A paste of text into a field (cells copied from a spreadsheet carry an
    // image too) stays a paste of text.
    const target = event.target as HTMLElement | null;
    const inField = !!target?.closest?.('input, textarea, [contenteditable="true"]');
    if (inField && event.clipboardData?.types.includes('text/plain')) return;
    const files = imageFilesOf(event.clipboardData?.items);
    if (!files.length) return;
    event.preventDefault();
    onFiles(files);
  }

  function start() {
    if (typeof window !== 'undefined') window.addEventListener('paste', onPaste);
  }
  function stop() {
    if (typeof window !== 'undefined') window.removeEventListener('paste', onPaste);
  }
  onBeforeUnmount(stop);
  return { start, stop };
}

/**
 * While a drop target is on screen, a file dropped next to it must not make
 * the browser open the image in place of the admin (and lose the form).
 */
export function useWindowDropGuard(active: () => boolean = () => true) {
  function guard(event: DragEvent) {
    if (active() && dragHasFiles(event.dataTransfer?.types)) event.preventDefault();
  }
  onMounted(() => {
    window.addEventListener('dragover', guard);
    window.addEventListener('drop', guard);
  });
  onBeforeUnmount(() => {
    window.removeEventListener('dragover', guard);
    window.removeEventListener('drop', guard);
  });
}
