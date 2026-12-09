import { describe, expect, it } from 'vitest';

import {
  altForUpload,
  checkImageFile,
  checkImagePixels,
  dragHasFiles,
  imageFilesOf,
  imageTypeOf,
  lastUploadedId,
  MEDIA_MAX_PIXELS,
  MEDIA_MAX_UPLOAD_BYTES,
  megabytes,
  planUploads,
  progressRatio,
  queueSummary,
  type UploadItem,
} from './mediaUpload';

const MB = 1024 * 1024;
const file = (name: string, type: string, size = 1000) => ({ name, type, size });

describe('checkImageFile', () => {
  it('accepts JPEG, PNG, WebP and AVIF under the server cap', () => {
    expect(checkImageFile(file('a.jpg', 'image/jpeg'))).toBeNull();
    expect(checkImageFile(file('a.png', 'image/png'))).toBeNull();
    expect(checkImageFile(file('a.webp', 'image/webp', MEDIA_MAX_UPLOAD_BYTES))).toBeNull();
    expect(checkImageFile(file('a.avif', 'image/avif', 100))).toBeNull();
    // Some systems give no type for .avif yet: the extension decides.
    expect(checkImageFile(file('b.avif', '', 100))).toBeNull();
  });

  it('refuses another format with its name', () => {
    expect(checkImageFile(file('logo.svg', 'image/svg+xml'))).toEqual({
      key: 'media.file_bad_type',
      params: { name: 'logo.svg' },
    });
    expect(checkImageFile(file('doc.pdf', 'application/pdf'))?.key).toBe('media.file_bad_type');
    expect(checkImageFile(file('a.gif', 'image/gif'))?.key).toBe('media.file_bad_type');
  });

  it('falls back on the extension when the browser gives no type', () => {
    expect(checkImageFile(file('photo.JPEG', ''))).toBeNull();
    expect(checkImageFile(file('notes.txt', ''))?.key).toBe('media.file_bad_type');
    expect(imageTypeOf(file('x.jpg', 'image/jpg'))).toBe('image/jpeg');
  });

  it('refuses an empty file and one over the cap, with the sizes', () => {
    expect(checkImageFile(file('a.png', 'image/png', 0))?.key).toBe('media.file_empty');
    expect(checkImageFile(file('big.jpg', 'image/jpeg', 12.34 * MB))).toEqual({
      key: 'media.file_too_large',
      params: { name: 'big.jpg', size: 12.3, max: 8 },
    });
    expect(checkImageFile(file('a.jpg', 'image/jpeg', 3 * MB), 2 * MB)?.key).toBe(
      'media.file_too_large',
    );
  });

  it('rounds megabytes to one decimal', () => {
    expect(megabytes(MEDIA_MAX_UPLOAD_BYTES)).toBe(8);
    expect(megabytes(1.25 * MB)).toBe(1.3);
  });
});

describe('checkImagePixels', () => {
  it('mirrors the API cap of 40 million pixels', () => {
    expect(MEDIA_MAX_PIXELS).toBe(40_000_000);
  });

  it('accepts an image up to the cap, refuses one beyond with its dimensions', () => {
    expect(checkImagePixels('a.jpg', { width: 8000, height: 5000 })).toBeNull();
    expect(checkImagePixels('big.jpg', { width: 8001, height: 5000 })).toEqual({
      key: 'media.file_too_many_pixels',
      params: { name: 'big.jpg', width: 8001, height: 5000, max: 40 },
    });
    expect(checkImagePixels('a.png', { width: 2000, height: 1000 }, 1_500_000)?.params['max']).toBe(
      1.5,
    );
  });

  it('leaves an image whose dimensions are unknown to the server', () => {
    expect(checkImagePixels('a.jpg', null)).toBeNull();
    expect(checkImagePixels('a.jpg', undefined)).toBeNull();
    expect(checkImagePixels('a.jpg', { width: 0, height: 0 })).toBeNull();
    expect(checkImagePixels('a.jpg', { width: Number.NaN, height: 10 })).toBeNull();
  });

  it('is applied by checkImageFile after the type and weight', () => {
    const huge = { width: 10_000, height: 10_000 };
    expect(checkImageFile(file('a.jpg', 'image/jpeg'), undefined, huge)?.key).toBe(
      'media.file_too_many_pixels',
    );
    expect(checkImageFile(file('a.gif', 'image/gif'), undefined, huge)?.key).toBe(
      'media.file_bad_type',
    );
    expect(checkImageFile(file('a.jpg', 'image/jpeg', 9 * MB), undefined, huge)?.key).toBe(
      'media.file_too_large',
    );
  });
});

describe('planUploads', () => {
  it('refuses a file over the pixel cap and keeps its room for the next one', () => {
    const files = [
      file('huge.jpg', 'image/jpeg'),
      file('unknown.png', 'image/png'),
      file('ok.webp', 'image/webp'),
    ];
    const { items, accepted } = planUploads(files, {
      room: 2,
      sizes: [{ width: 9000, height: 9000 }, null, { width: 1200, height: 800 }],
    });
    expect(items.map((i) => [i.name, i.status, i.problem?.key])).toEqual([
      ['huge.jpg', 'refused', 'media.file_too_many_pixels'],
      ['unknown.png', 'waiting', undefined],
      ['ok.webp', 'waiting', undefined],
    ]);
    expect(accepted.map((a) => a.file.name)).toEqual(['unknown.png', 'ok.webp']);
  });

  it('queues the valid files and refuses the others in order', () => {
    const files = [
      file('a.jpg', 'image/jpeg'),
      file('b.gif', 'image/gif'),
      file('c.png', 'image/png'),
    ];
    const { items, accepted } = planUploads(files);
    expect(items.map((i) => [i.id, i.name, i.status])).toEqual([
      [1, 'a.jpg', 'waiting'],
      [2, 'b.gif', 'refused'],
      [3, 'c.png', 'waiting'],
    ]);
    expect(accepted.map((a) => a.file.name)).toEqual(['a.jpg', 'c.png']);
    expect(accepted[0]?.item).toBe(items[0]);
  });

  it('refuses the valid files beyond the room left', () => {
    const files = [
      file('a.jpg', 'image/jpeg'),
      file('bad.svg', 'image/svg+xml'),
      file('b.jpg', 'image/jpeg'),
    ];
    const { items, accepted } = planUploads(files, { room: 1, firstId: 10 });
    expect(accepted.map((a) => a.file.name)).toEqual(['a.jpg']);
    expect(items[1]?.problem?.key).toBe('media.file_bad_type');
    expect(items[2]).toMatchObject({
      id: 12,
      status: 'refused',
      problem: { key: 'media.file_no_room', params: { name: 'b.jpg' } },
    });
  });

  it('accepts nothing when there is no room', () => {
    expect(planUploads([file('a.jpg', 'image/jpeg')], { room: 0 }).accepted).toEqual([]);
  });
});

describe('queue state', () => {
  const items: UploadItem[] = [
    { id: 1, name: 'a', status: 'done', progress: 1, assetId: 'A' },
    { id: 2, name: 'b', status: 'refused', progress: 0 },
    { id: 3, name: 'c', status: 'done', progress: 1, assetId: 'C' },
    { id: 4, name: 'd', status: 'failed', progress: 0.4, error: 'x' },
    { id: 5, name: 'e', status: 'uploading', progress: 0.5 },
    { id: 6, name: 'f', status: 'waiting', progress: 0 },
  ];

  it('counts done, failed and pending files', () => {
    expect(queueSummary(items)).toEqual({ total: 6, done: 2, failed: 2, pending: 2 });
    expect(queueSummary([])).toEqual({ total: 0, done: 0, failed: 0, pending: 0 });
  });

  it('finds the last uploaded asset', () => {
    expect(lastUploadedId(items)).toBe('C');
    expect(lastUploadedId(items.slice(1, 2))).toBeNull();
  });

  it('computes a bounded progress ratio', () => {
    expect(progressRatio(50, 200)).toBe(0.25);
    expect(progressRatio(300, 200)).toBe(1);
    expect(progressRatio(10, undefined)).toBe(0);
    expect(progressRatio(10, 0)).toBe(0);
  });
});

describe('drag and paste', () => {
  it('tells a drag of files from another drag', () => {
    expect(dragHasFiles(['Files'])).toBe(true);
    expect(dragHasFiles(['text/plain', 'text/uri-list'])).toBe(false);
    expect(dragHasFiles(undefined)).toBe(false);
  });

  it('keeps only the image files of a paste', () => {
    const png = { name: 'image.png' } as File;
    const items = [
      { kind: 'string', type: 'text/plain', getAsFile: () => null },
      { kind: 'file', type: 'image/png', getAsFile: () => png },
      { kind: 'file', type: 'application/pdf', getAsFile: () => ({}) as File },
      { kind: 'file', type: 'image/jpeg', getAsFile: () => null },
    ];
    expect(imageFilesOf(items)).toEqual([png]);
    expect(imageFilesOf(null)).toEqual([]);
  });
});

describe('altForUpload', () => {
  it('sends the typed alt with a single accepted file only', () => {
    expect(altForUpload(1, 'Baie de serveurs')).toBe('Baie de serveurs');
    expect(altForUpload(2, 'Baie de serveurs')).toBeNull();
    expect(altForUpload(0, 'Baie de serveurs')).toBeNull();
    expect(altForUpload(1, undefined)).toBeNull();
  });
});
