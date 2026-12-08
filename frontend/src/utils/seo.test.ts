import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { cataloguePath, localeLinks, offeredLocales } from './seo';

describe('canonical and hreflang links', () => {
  beforeEach(() => vi.stubEnv('VITE_PUBLIC_SITE_URL', 'https://shop.pf/'));
  afterEach(() => vi.unstubAllEnvs());

  it('gives a French page its plain address and every language', () => {
    const links = localeLinks('/catalogue?cat=abc', 'fr');
    expect(links?.canonical).toBe('https://shop.pf/catalogue?cat=abc');
    expect(links?.link).toEqual({
      canonical: { rel: 'canonical', href: 'https://shop.pf/catalogue?cat=abc' },
      hreflang_fr: { rel: 'alternate', hreflang: 'fr', href: 'https://shop.pf/catalogue?cat=abc' },
      hreflang_en: {
        rel: 'alternate',
        hreflang: 'en',
        href: 'https://shop.pf/catalogue?cat=abc&lang=en',
      },
      hreflang_default: {
        rel: 'alternate',
        hreflang: 'x-default',
        href: 'https://shop.pf/catalogue?cat=abc',
      },
    });
  });

  it('makes the ?lang=en address the canonical of the English page', () => {
    const links = localeLinks('/produit/p1/pc-bureau', 'en');
    expect(links?.canonical).toBe('https://shop.pf/produit/p1/pc-bureau?lang=en');
    expect(links?.link['canonical']?.href).toBe('https://shop.pf/produit/p1/pc-bureau?lang=en');
    expect(links?.link['hreflang_fr']?.href).toBe('https://shop.pf/produit/p1/pc-bureau');
    expect(links?.link['hreflang_default']?.href).toBe('https://shop.pf/produit/p1/pc-bureau');
  });

  it('names only the languages the shop offers, none when it offers one', () => {
    const links = localeLinks('/', 'fr', ['fr']);
    expect(links?.link).toEqual({ canonical: { rel: 'canonical', href: 'https://shop.pf/' } });
    expect(offeredLocales(['en', 'fr', 'de'])).toEqual(['fr', 'en']);
    expect(offeredLocales([])).toEqual(['fr', 'en']);
  });

  it('gives nothing without a public site URL', () => {
    vi.stubEnv('VITE_PUBLIC_SITE_URL', '');
    expect(localeLinks('/', 'en')).toBeNull();
  });

  it('builds a category page address', () => {
    expect(cataloguePath('abc')).toBe('/catalogue?cat=abc');
    expect(cataloguePath(null)).toBe('/catalogue');
  });
});
