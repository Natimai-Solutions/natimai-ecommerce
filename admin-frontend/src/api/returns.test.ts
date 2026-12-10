import { beforeEach, describe, expect, it, vi } from 'vitest';

const { download } = vi.hoisted(() => ({ download: vi.fn() }));
// The module builds its label tables from the app's i18n: no matter here.
vi.mock('@/i18n/global', () => ({ labels: () => ({}) }));
vi.mock('@/boot/api', () => ({ http: { download } }));

import { downloadReturnPhoto } from './returns';

describe('downloadReturnPhoto', () => {
  beforeEach(() => {
    download.mockReset().mockResolvedValue(undefined);
  });

  it('saves the photo under its own file name, through the shared download', async () => {
    await downloadReturnPhoto('r1', { id: 'p1', filename: 'rayure.jpg' });
    expect(download).toHaveBeenCalledWith('/admin/returns/r1/photos/p1', 'rayure.jpg');
  });
});
