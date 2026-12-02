import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';

const { getPackPage } = vi.hoisted(() => ({ getPackPage: vi.fn() }));
vi.mock('@/api/packs', () => ({ getPackPage }));
vi.mock('@/utils/errors', () => ({ apiErrorMessage: () => null }));

import { usePackPageStore } from './packPage';

describe('configuration page: switching configurations', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    getPackPage.mockReset();
  });

  it('drops the previous configuration while the next one loads', async () => {
    getPackPage.mockResolvedValueOnce({ id: 'a' });
    const store = usePackPageStore();
    await store.load('poste-bureau', 'fr');
    expect(store.pack?.id).toBe('a');

    let answer: (value: unknown) => void = () => {};
    getPackPage.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    const next = store.load('poste-montage', 'fr');
    expect(store.pack).toBeNull();
    expect(store.loading).toBe(true);

    answer({ id: 'b' });
    await next;
    expect(store.pack?.id).toBe('b');
  });

  it('keeps the same configuration on screen while it reloads for another language', async () => {
    getPackPage.mockResolvedValueOnce({ id: 'a' });
    const store = usePackPageStore();
    await store.load('poste-bureau', 'fr');

    let answer: (value: unknown) => void = () => {};
    getPackPage.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    const next = store.load('poste-bureau', 'en');
    expect(store.pack?.id).toBe('a');

    answer({ id: 'a' });
    await next;
  });
});
