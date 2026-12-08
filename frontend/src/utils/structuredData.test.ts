import { describe, expect, it } from 'vitest';

import type { ShopPublicConfig } from '@/stores/shopModules';

import {
  normalizeGtin,
  offerSeller,
  ogLocale,
  productIdentifiers,
  shopJsonLd,
  siteOpenGraph,
} from './structuredData';

const SITE = 'https://shop.example';

const located: ShopPublicConfig = {
  country_code: 'xx',
  social_links: ['https://social.example/shop'],
  shop_identity: {
    store_type: 'ComputerStore',
    street_address: '12 Main Street',
    postal_code: '12345',
    locality: 'Sampletown',
    region: 'Sample Island',
    latitude: -17.5,
    longitude: -149.5,
    telephone: '+00 40 00 00 00',
    opening_hours: [{ days: ['Monday', 'Friday'], opens: '08:00', closes: '17:00' }],
    areas_served: ['Sample Island', 'Other Island'],
    in_store_pickup: true,
    google_business_url: 'https://maps.example/shop',
  },
};

function ld(config: ShopPublicConfig, logo: string | null = null) {
  return shopJsonLd({ name: 'Shop', siteUrl: SITE, logo, languages: ['fr', 'en'], config });
}

describe('the shop on the homepage', () => {
  it('is an organization when no address is set, with nothing invented', () => {
    const data = ld({ country_code: 'XX', shop_identity: { store_type: 'ComputerStore' } });
    expect(data['@type']).toBe('Organization');
    for (const key of [
      'address',
      'geo',
      'telephone',
      'openingHoursSpecification',
      'areaServed',
      'sameAs',
      'logo',
      'image',
    ]) {
      expect(data).not.toHaveProperty(key);
    }
    expect(data['@id']).toBe(`${SITE}/#shop`);
  });

  it('is a store with its address, position, hours and area served', () => {
    const data = ld(located, 'https://cdn.example/logo.png');
    expect(data).toMatchObject({
      '@type': 'ComputerStore',
      name: 'Shop',
      url: `${SITE}/`,
      logo: 'https://cdn.example/logo.png',
      image: 'https://cdn.example/logo.png',
      telephone: '+00 40 00 00 00',
      address: {
        '@type': 'PostalAddress',
        streetAddress: '12 Main Street',
        postalCode: '12345',
        addressLocality: 'Sampletown',
        addressRegion: 'Sample Island',
        addressCountry: 'XX',
      },
      geo: { '@type': 'GeoCoordinates', latitude: -17.5, longitude: -149.5 },
      openingHoursSpecification: [
        {
          '@type': 'OpeningHoursSpecification',
          dayOfWeek: ['https://schema.org/Monday', 'https://schema.org/Friday'],
          opens: '08:00',
          closes: '17:00',
        },
      ],
      areaServed: [
        { '@type': 'Place', name: 'Sample Island' },
        { '@type': 'Place', name: 'Other Island' },
      ],
      sameAs: ['https://social.example/shop', 'https://maps.example/shop'],
    });
  });

  it('leaves out the empty parts of the address', () => {
    const data = ld({ shop_identity: { locality: 'Sampletown' } });
    expect(data['@type']).toBe('Store');
    expect(data['address']).toEqual({ '@type': 'PostalAddress', addressLocality: 'Sampletown' });
    expect(data).not.toHaveProperty('geo');
  });
});

describe('the seller of an offer', () => {
  it('points at the homepage node', () => {
    expect(offerSeller(located, 'Shop', SITE)).toEqual({
      '@type': 'ComputerStore',
      '@id': `${SITE}/#shop`,
      name: 'Shop',
    });
    expect(offerSeller({}, 'Shop', SITE)['@type']).toBe('Organization');
  });
});

describe('product identifiers', () => {
  it('keeps valid GTINs only, as digits', () => {
    expect(normalizeGtin('4006381333931')).toBe('4006381333931');
    expect(normalizeGtin('400-6381 333931')).toBe('4006381333931');
    expect(normalizeGtin('96385074')).toBe('96385074'); // EAN-8
    expect(normalizeGtin('036000291452')).toBe('036000291452'); // UPC-A
    expect(normalizeGtin('4006381333932')).toBeNull(); // bad check digit
    expect(normalizeGtin('12345')).toBeNull();
    expect(normalizeGtin('ABC4006381333')).toBeNull();
    expect(normalizeGtin(null)).toBeNull();
  });

  it('gives the part number as mpn, never a sku', () => {
    expect(productIdentifiers({ vendor_part_number: ' X1-ABC ', ean: '4006381333931' })).toEqual({
      mpn: 'X1-ABC',
      gtin: '4006381333931',
    });
    expect(productIdentifiers({ vendor_part_number: null, ean: 'none' })).toEqual({});
  });
});

describe('Open Graph site tags', () => {
  it('names the locale with the shop country', () => {
    expect(ogLocale('fr', 'pf')).toBe('fr_PF');
    expect(ogLocale('en', '')).toBe('en');
  });

  it('adds the other languages as alternates and the site name', () => {
    expect(
      siteOpenGraph({ siteName: 'Shop', locale: 'en', available: ['fr', 'en'], countryCode: 'XX' }),
    ).toEqual({
      ogLocale: { property: 'og:locale', content: 'en_XX' },
      ogSiteName: { property: 'og:site_name', content: 'Shop' },
      ogLocale_fr: { property: 'og:locale:alternate', content: 'fr_XX' },
    });
  });
});
