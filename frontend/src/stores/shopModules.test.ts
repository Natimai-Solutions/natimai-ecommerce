import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { configureFormatting, formatContext } from '@app/utils';

const { get } = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('@/boot/api', () => ({ api: { get } }));

import { useShopModulesStore } from './shopModules';

describe('shop time zone and currency in the browser (audit 2026-11)', () => {
  const reset = () => configureFormatting({ timeZone: 'Pacific/Tahiti', currency: 'XPF' });
  beforeEach(() => {
    setActivePinia(createPinia());
    get.mockReset();
    reset();
  });
  afterEach(reset);

  it('applies the zone of the state hydrated from the server render', async () => {
    const store = useShopModulesStore();
    // As hydrated from the SSR payload: loaded, no request needed.
    store.config = { timezone: 'Europe/Paris' };
    store.loaded = true;

    await store.load();

    expect(get).not.toHaveBeenCalled();
    expect(formatContext().timeZone).toBe('Europe/Paris');
  });

  it('applies the reference currency of the loaded configuration', async () => {
    get.mockResolvedValue({ data: { timezone: 'Europe/Paris', reference_currency: 'EUR' } });

    await useShopModulesStore().load();

    expect(formatContext()).toMatchObject({ timeZone: 'Europe/Paris', currency: 'EUR' });
  });
});

describe('modules not loaded yet', () => {
  beforeEach(() => setActivePinia(createPinia()));

  it('counts as on, except for a module off by default (the blog)', () => {
    const store = useShopModulesStore();
    expect(store.isOn('messaging')).toBe(true);
    expect(store.isOn('blog', false)).toBe(false);
    store.modules = { blog: true };
    expect(store.isOn('blog', false)).toBe(true);
  });
});
