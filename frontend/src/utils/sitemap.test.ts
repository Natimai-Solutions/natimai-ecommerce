import { describe, expect, it } from 'vitest';

import { SITEMAP_MAX_URLS, buildSitemap } from './sitemap';

function urls(xml: string): string[] {
  return [...xml.matchAll(/<url>(.*?)<\/url>/g)].map((m) => m[1] ?? '');
}

function locs(xml: string): string[] {
  return [...xml.matchAll(/<loc>(.*?)<\/loc>/g)].map((m) => m[1] ?? '');
}

describe('sitemap.xml', () => {
  it('lists every page in both languages with its hreflang alternates', () => {
    const xml = buildSitemap('https://shop.pf/', {
      products: [{ id: 'p1', name: 'Écran 27"', modify_at: '2026-11-20T10:00:00Z' }],
      categories: [{ id: 'c1', modify_at: '2026-11-21T10:00:00Z' }],
    });
    expect(xml).toContain(
      '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">',
    );
    const all = locs(xml);
    expect(all).toContain('https://shop.pf/');
    expect(all).toContain('https://shop.pf/?lang=en');
    expect(all).toContain('https://shop.pf/produit/p1/ecran-27');
    expect(all).toContain('https://shop.pf/produit/p1/ecran-27?lang=en');
    // A category page: the & of its query escaped.
    expect(all).toContain('https://shop.pf/catalogue?cat=c1');
    expect(all).toContain('https://shop.pf/catalogue?cat=c1&amp;lang=en');

    const english = urls(xml).find((u) =>
      u.includes('<loc>https://shop.pf/catalogue?cat=c1&amp;lang=en</loc>'),
    );
    expect(english).toBeDefined();
    expect(english).toContain(
      '<xhtml:link rel="alternate" hreflang="fr" href="https://shop.pf/catalogue?cat=c1"/>',
    );
    expect(english).toContain(
      '<xhtml:link rel="alternate" hreflang="en" href="https://shop.pf/catalogue?cat=c1&amp;lang=en"/>',
    );
    expect(english).toContain(
      '<xhtml:link rel="alternate" hreflang="x-default" href="https://shop.pf/catalogue?cat=c1"/>',
    );
    expect(english).toContain('<lastmod>2026-11-21</lastmod>');
  });

  it('keeps the existing sections (brands, configurations, blog)', () => {
    const xml = buildSitemap('https://shop.pf', {
      brands: [{ slug: 'hp', modify_at: null }],
      packs: [{ slug: 'pack-bureau' }],
      posts: [{ slug: 'quel-nas', modify_at: '2026-10-01T00:00:00Z' }],
    });
    const all = locs(xml);
    for (const path of [
      '/marques',
      '/marque/hp',
      '/configuration/pack-bureau',
      '/conseils',
      '/conseils/quel-nas',
    ]) {
      expect(all).toContain(`https://shop.pf${path}`);
      expect(all).toContain(`https://shop.pf${path}?lang=en`);
    }
  });

  it('leaves the blog and brand index out when there is none', () => {
    const all = locs(buildSitemap('https://shop.pf', { posts: null, brands: [] }));
    expect(all).not.toContain('https://shop.pf/conseils');
    expect(all).not.toContain('https://shop.pf/marques');
  });

  it('lists one language without alternates when the shop offers only one', () => {
    const xml = buildSitemap('https://shop.pf', { locales: ['fr'], categories: [{ id: 'c1' }] });
    expect(xml).not.toContain('xhtml:link');
    expect(locs(xml)).toContain('https://shop.pf/catalogue?cat=c1');
    expect(xml).not.toContain('lang=en');
  });

  it("uses the product page's slug the API gives", () => {
    const xml = buildSitemap('https://shop.pf', {
      locales: ['fr'],
      products: [{ id: 'p1', name: 'Demo screen', slug: 'ecran-de-demonstration' }],
    });
    expect(locs(xml)).toContain('https://shop.pf/produit/p1/ecran-de-demonstration');
  });

  it('never exceeds the URLs a sitemap file may hold: the oldest products go', () => {
    const products = Array.from({ length: SITEMAP_MAX_URLS }, (_, i) => ({
      id: `p${i}`,
      name: `Produit ${i}`,
    }));
    const xml = buildSitemap('https://shop.pf', { products });
    const all = locs(xml);
    expect(all.length).toBeLessThanOrEqual(SITEMAP_MAX_URLS);
    expect(all).toContain('https://shop.pf/produit/p0/produit-0');
    expect(all).not.toContain(
      `https://shop.pf/produit/p${SITEMAP_MAX_URLS - 1}/produit-${SITEMAP_MAX_URLS - 1}`,
    );
    expect(all).toContain('https://shop.pf/cgv?lang=en');
  });
});
