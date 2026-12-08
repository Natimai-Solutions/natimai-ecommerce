import { describe, expect, it } from 'vitest';

import type { ShopPublicConfig } from '@/stores/shopModules';

import { countryName, footerLocalParts, localText, shopAddressLine, shopPlace } from './localSeo';

/** A fake `t`: the key and its parameters, to see which text was chosen. */
const t = (key: string, params: Record<string, unknown> = {}) =>
  `${key}${Object.keys(params).length ? ` ${JSON.stringify(params)}` : ''}`;

describe('the place named in the local wording', () => {
  it('is the region typed in the back-office first', () => {
    expect(
      shopPlace({ country_code: 'DE', shop_identity: { region: ' Sample Island ' } }, 'fr'),
    ).toBe('Sample Island');
  });

  it('is else the country, in the page language', () => {
    expect(shopPlace({ country_code: 'DE' }, 'en')).toBe('Germany');
    expect(shopPlace({ country_code: 'DE' }, 'fr')).toBe('Allemagne');
  });

  it('is else the territory label, else nothing', () => {
    expect(shopPlace({ territory_label: 'Somewhere' }, 'fr')).toBe('Somewhere');
    expect(shopPlace({}, 'fr')).toBe('');
    expect(shopPlace(null, 'fr')).toBe('');
    expect(countryName('not a code', 'fr')).toBe('');
  });
});

describe('local texts', () => {
  it('use the _local key with a place', () => {
    expect(localText(t, 'brand.meta_description', 'Isle', { name: 'HP' })).toBe(
      'brand.meta_description_local {"name":"HP","place":"Isle"}',
    );
  });

  it('use the plain key without one (no dangling preposition)', () => {
    expect(localText(t, 'brand.meta_description', '', { name: 'HP' })).toBe(
      'brand.meta_description {"name":"HP"}',
    );
  });
});

describe('the footer local line', () => {
  const config: ShopPublicConfig = {
    shop_identity: {
      street_address: '12 Main Street',
      postal_code: '12345',
      locality: 'Sampletown',
      region: 'Sample Island',
      areas_served: ['Sample Island', ' ', 'Other Island'],
      in_store_pickup: true,
      telephone: '+00 40 00 00 00',
    },
  };

  it('lists delivery areas, pickup town and phone', () => {
    expect(footerLocalParts(config, t)).toEqual([
      { text: 'layout.local_delivery {"areas":"Sample Island, Other Island"}' },
      { text: 'layout.local_pickup {"locality":"Sampletown"}' },
      { text: '+00 40 00 00 00', href: 'tel:+0040000000' },
    ]);
    expect(shopAddressLine(config)).toBe('12 Main Street, 12345 Sampletown, Sample Island');
  });

  it('omits what is not set', () => {
    const bare: ShopPublicConfig = {
      shop_identity: { locality: 'Sampletown', in_store_pickup: false },
    };
    expect(footerLocalParts(bare, t)).toEqual([]);
    expect(shopAddressLine(bare)).toBe('Sampletown');
    expect(footerLocalParts({}, t)).toEqual([]);
    expect(shopAddressLine({})).toBe('');
    // A region alone is no address.
    expect(shopAddressLine({ shop_identity: { region: 'Sample Island' } })).toBe('');
  });
});
