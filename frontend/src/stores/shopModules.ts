import { defineStore } from 'pinia';
import { ref } from 'vue';
import { configureFormatting } from '@app/utils';

import { api } from '@/boot/api';

/** One group of days sharing a time range (`HH:MM`, the shop's zone). */
export interface ShopOpeningHours {
  /** schema.org day names (`Monday`…). */
  days: string[];
  opens: string;
  closes: string;
}

/** The shop as a place, for local search (Admin → Settings → local).
 *  Unset parts are null or empty: they are left out everywhere. */
export interface ShopIdentity {
  store_type?: string;
  street_address?: string | null;
  postal_code?: string | null;
  /** City or town. */
  locality?: string | null;
  /** Island or region: also the place named in the local wording. */
  region?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  /** The legal identity's contact phone. */
  telephone?: string | null;
  opening_hours?: ShopOpeningHours[];
  areas_served?: string[];
  in_store_pickup?: boolean;
  google_business_url?: string | null;
}

/** What `GET /system/config` tells every visitor (no secrets). */
export interface ShopPublicConfig {
  shop_name?: string;
  /** Name of the territory profile (in the shop's language). */
  territory_label?: string;
  reference_currency?: string;
  /** ISO country of the shop: its zone tree (islands) is the destination list. */
  country_code?: string;
  modules?: Record<string, boolean>;
  /** Language when the visitor states none, and the languages offered (R7). */
  default_locale?: string;
  available_locales?: string[];
  /** IANA time zone of the dates shown to customers. */
  timezone?: string;
  /** Display currency proposed to a visitor who chose none. */
  default_display_currency?: string;
  /** Cloudflare Turnstile site key of the public forms; null = no captcha. */
  captcha_site_key?: string | null;
  /** The shop's pages on social networks (https), for the JSON-LD. */
  social_links?: string[];
  shop_identity?: ShopIdentity;
  /** Logo and site icon chosen in the back-office (R9 / T9). */
  branding?: {
    logo?: { src: string; srcset?: string | null; width: number; height: number } | null;
    icon?: { base: string; sizes: number[]; manifest: string } | null;
  };
}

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
      const { data } = await api.get<ShopPublicConfig>('/system/config');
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
