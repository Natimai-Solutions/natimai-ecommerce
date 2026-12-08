/**
 * Local wording of the storefront (titles, descriptions, footer): the place
 * the shop serves comes from its settings, never from the code. Every text
 * that names a place has a `_local` twin; without a place the plain text is
 * used, so no sentence is left with a dangling preposition.
 */
import type { ShopPublicConfig } from '@/stores/shopModules';

type Translate = (key: string, params?: Record<string, unknown>) => string;

/** The country's name in a language (`DE` → « Allemagne » /
 *  "Germany"); '' when unknown or not supported by the runtime. */
export function countryName(code: string | null | undefined, locale: string): string {
  const country = (code ?? '').trim().toUpperCase();
  if (!/^[A-Z]{2}$/.test(country)) return '';
  try {
    const name = new Intl.DisplayNames([locale], { type: 'region' }).of(country);
    return name && name !== country ? name : '';
  } catch {
    return '';
  }
}

/**
 * The place named in the local wording: the island or region typed in the
 * back-office, else the shop's country in the page's language, else the
 * territory profile's label; '' when nothing is known.
 */
export function shopPlace(config: ShopPublicConfig | null | undefined, locale: string): string {
  const region = config?.shop_identity?.region?.trim();
  if (region) return region;
  return countryName(config?.country_code, locale) || config?.territory_label?.trim() || '';
}

/** `t(key)` without a place, `t(key + '_local')` with one (`{place}`). */
export function localText(
  t: Translate,
  key: string,
  place: string,
  params: Record<string, unknown> = {},
): string {
  return place ? t(`${key}_local`, { ...params, place }) : t(key, params);
}

export interface FooterPart {
  text: string;
  /** A `tel:` link (the phone). */
  href?: string;
}

/**
 * The parts of the footer's local line, each already worded: « Livraison :
 * <areas> », « Retrait en boutique : <town> », the phone. Unset parts are left
 * out (pickup needs both the setting and a town).
 */
export function footerLocalParts(
  config: ShopPublicConfig | null | undefined,
  t: Translate,
): FooterPart[] {
  const identity = config?.shop_identity;
  if (!identity) return [];
  const parts: FooterPart[] = [];
  const areas = (identity.areas_served ?? []).map((a) => a.trim()).filter(Boolean);
  if (areas.length) parts.push({ text: t('layout.local_delivery', { areas: areas.join(', ') }) });
  const locality = identity.locality?.trim();
  if (identity.in_store_pickup && locality) {
    parts.push({ text: t('layout.local_pickup', { locality }) });
  }
  const phone = identity.telephone?.trim();
  const href = phone ? telHref(phone) : null;
  if (phone) parts.push(href ? { text: phone, href } : { text: phone });
  return parts;
}

/** The shop's postal address on one line (street, postal code and town,
 *  island or region); '' while neither a street nor a town is set (a region
 *  alone is no address: same rule as the JSON-LD's `Store`). */
export function shopAddressLine(config: ShopPublicConfig | null | undefined): string {
  const identity = config?.shop_identity;
  if (!identity || (!identity.street_address?.trim() && !identity.locality?.trim())) return '';
  const town = [identity.postal_code, identity.locality]
    .map((part) => part?.trim())
    .filter(Boolean)
    .join(' ');
  const region = identity.region?.trim();
  return [identity.street_address?.trim(), town, region !== identity.locality?.trim() ? region : '']
    .filter(Boolean)
    .join(', ');
}

/** `tel:` link of a phone number (a leading + kept, digits only). */
export function telHref(phone: string): string | null {
  const digits = phone.replace(/\D/g, '');
  return digits ? `tel:${phone.trim().startsWith('+') ? '+' : ''}${digits}` : null;
}
