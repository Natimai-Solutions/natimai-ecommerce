/**
 * schema.org data of the storefront (JSON-LD), as pure functions: the shop
 * (homepage), the seller of an offer, a product's identifiers, `og:locale`.
 * Every part comes from the shop's settings; an unset part is left out.
 */
import type { ShopPublicConfig } from '@/stores/shopModules';

type Json = Record<string, unknown>;

/** `@id` of the shop's node, shared by the homepage and the offers. */
export function shopNodeId(siteUrl: string): string {
  return `${siteUrl}/#shop`;
}

/** The shop's schema.org type: a store (`Store`, `ComputerStore`…) when it
 *  has a postal address, else an `Organization` (online only). */
export function shopSchemaType(config: ShopPublicConfig | null | undefined): string {
  const identity = config?.shop_identity;
  const located = Boolean(identity?.street_address?.trim() || identity?.locality?.trim());
  return located ? identity?.store_type?.trim() || 'Store' : 'Organization';
}

function filled(value: string | null | undefined): string | undefined {
  const text = (value ?? '').trim();
  return text || undefined;
}

/** Drops the keys whose value is undefined, an empty string or an empty list. */
function compact(data: Json): Json {
  return Object.fromEntries(
    Object.entries(data).filter(
      ([, v]) => v !== undefined && v !== '' && !(Array.isArray(v) && v.length === 0),
    ),
  );
}

export interface ShopJsonLdInput {
  name: string;
  /** Public origin of the storefront, without a trailing slash. */
  siteUrl: string;
  logo?: string | null | undefined;
  /** Languages of the customer service. */
  languages: string[];
  config: ShopPublicConfig | null | undefined;
}

/**
 * The homepage's description of the shop: `Organization`, or a store with
 * its address, position, phone, opening hours and area served when they are
 * set. `sameAs` lists the social pages and the Google Business Profile.
 */
export function shopJsonLd(input: ShopJsonLdInput): Json {
  const { config, siteUrl } = input;
  const identity = config?.shop_identity ?? {};
  const type = shopSchemaType(config);
  const sameAs = [
    ...(config?.social_links ?? []),
    ...(identity.google_business_url ? [identity.google_business_url] : []),
  ].filter((url, index, all) => url && all.indexOf(url) === index);
  const data: Json = {
    '@context': 'https://schema.org',
    '@type': type,
    '@id': shopNodeId(siteUrl),
    name: input.name,
    url: `${siteUrl}/`,
    logo: filled(input.logo),
    telephone: filled(identity.telephone),
    sameAs,
    contactPoint: {
      '@type': 'ContactPoint',
      contactType: 'customer service',
      url: `${siteUrl}/contact`,
      availableLanguage: input.languages,
      ...(filled(identity.telephone) ? { telephone: filled(identity.telephone) } : {}),
    },
  };
  const areas = (identity.areas_served ?? []).map((a) => a.trim()).filter(Boolean);
  if (areas.length) {
    data['areaServed'] = areas.map((name) => ({ '@type': 'Place', name }));
  }
  if (type !== 'Organization') {
    // A store's own image: the logo, when there is one.
    data['image'] = filled(input.logo);
    const address = compact({
      '@type': 'PostalAddress',
      streetAddress: filled(identity.street_address),
      postalCode: filled(identity.postal_code),
      addressLocality: filled(identity.locality),
      addressRegion: filled(identity.region),
      addressCountry: filled(config?.country_code)?.toUpperCase(),
    });
    data['address'] = address;
    if (typeof identity.latitude === 'number' && typeof identity.longitude === 'number') {
      data['geo'] = {
        '@type': 'GeoCoordinates',
        latitude: identity.latitude,
        longitude: identity.longitude,
      };
    }
    const hours = identity.opening_hours ?? [];
    if (hours.length) {
      data['openingHoursSpecification'] = hours.map((h) => ({
        '@type': 'OpeningHoursSpecification',
        dayOfWeek: h.days.map((day) => `https://schema.org/${day}`),
        opens: h.opens,
        closes: h.closes,
      }));
    }
  }
  return compact(data);
}

/** The seller of an offer: a reference to the homepage's shop node. */
export function offerSeller(
  config: ShopPublicConfig | null | undefined,
  name: string,
  siteUrl: string,
): Json {
  return { '@type': shopSchemaType(config), '@id': shopNodeId(siteUrl), name };
}

/**
 * A GTIN (EAN-8, UPC-A, EAN-13, GTIN-14) as digits only, or null when the
 * text is not one: wrong length or check digit.
 */
export function normalizeGtin(value: string | null | undefined): string | null {
  const digits = (value ?? '').replace(/[\s-]/g, '');
  if (!/^\d+$/.test(digits) || ![8, 12, 13, 14].includes(digits.length)) return null;
  // GS1 check digit: weights 3 and 1 from the right, check digit excluded.
  const body = digits.slice(0, -1);
  let sum = 0;
  for (let i = 0; i < body.length; i += 1) {
    const digit = Number(body[body.length - 1 - i]);
    sum += digit * (i % 2 === 0 ? 3 : 1);
  }
  const check = (10 - (sum % 10)) % 10;
  return check === Number(digits.at(-1)) ? digits : null;
}

/**
 * A product's identifiers for JSON-LD: `mpn` (the manufacturer's part
 * number) and `gtin` (barcode, when valid). No `sku`: the shop keeps no
 * reference of its own, and a supplier's is not the seller's.
 */
export function productIdentifiers(product: {
  vendor_part_number?: string | null;
  ean?: string | null;
}): Json {
  const out: Json = {};
  const mpn = filled(product.vendor_part_number);
  if (mpn) out['mpn'] = mpn;
  const gtin = normalizeGtin(product.ean);
  if (gtin) out['gtin'] = gtin;
  return out;
}

/** `og:locale` of a language for the shop's country (`fr` + `PF` →
 *  `fr_PF`); the language alone when the country is unknown. */
export function ogLocale(locale: string, countryCode: string | null | undefined): string {
  const country = (countryCode ?? '').trim().toUpperCase();
  return /^[A-Z]{2}$/.test(country) ? `${locale}_${country}` : locale;
}

/** `og:site_name`, `og:locale` and one `og:locale:alternate` per other
 *  offered language, keyed for `useMeta`. */
export function siteOpenGraph(input: {
  siteName: string;
  locale: string;
  available: readonly string[];
  countryCode: string | null | undefined;
}): Record<string, { property: string; content: string }> {
  const meta: Record<string, { property: string; content: string }> = {
    ogLocale: { property: 'og:locale', content: ogLocale(input.locale, input.countryCode) },
  };
  if (input.siteName) meta['ogSiteName'] = { property: 'og:site_name', content: input.siteName };
  for (const code of input.available) {
    if (code === input.locale) continue;
    meta[`ogLocale_${code}`] = {
      property: 'og:locale:alternate',
      content: ogLocale(code, input.countryCode),
    };
  }
  return meta;
}
