import { defineStore } from 'pinia';
import { ref } from 'vue';
import { configureFormatting } from '@app/utils';

import { getShopConfig, type ShopPublicConfig } from '@/api/shopConfig';

/**
 * Shop configuration (`GET /system/config`): switched-on modules, languages,
 * time zone, default display currency. The storefront hides what belongs to
 * a switched-off module; an unknown module — config not loaded yet, older
 * API — counts as on: hiding a feature by mistake is worse than showing one.
 */
export const useShopModulesStore = defineStore('shopModules', () => {
  const modules = ref<Record<string, boolean>>({});
  const config = ref<ShopPublicConfig>({});
  const loaded = ref(false);

  /** `fallback`: what an unknown module counts as — `false` for a module
   *  off by default (the blog), whose links would lead to a 404. */
  function isOn(key: string, fallback = true): boolean {
    return modules.value[key] ?? fallback;
  }

  /** The shop's zone for dates and its reference currency for amounts —
   *  in the browser too (audit 2026-11): the state hydrated from the server
   *  render made `load()` return early, and the client kept formatting in
   *  the default zone. */
  function applyFormatting(): void {
    const { timezone, reference_currency } = config.value;
    if (timezone) configureFormatting({ timeZone: timezone });
    if (reference_currency) configureFormatting({ currency: reference_currency });
  }

  async function load(): Promise<void> {
    if (loaded.value) {
      applyFormatting();
      return;
    }
    try {
      const data = await getShopConfig();
      config.value = data;
      modules.value = data.modules ?? {};
      applyFormatting();
      // Set on success only: a failed server render must let the browser retry.
      loaded.value = true;
    } catch {
      // non-critical: everything stays visible
    }
  }

  return { modules, config, loaded, isOn, load };
});
