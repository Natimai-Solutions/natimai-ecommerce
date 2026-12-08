/**
 * The storefront's `sitemap.xml` (R8 / U6), served by the SSR server. Pure:
 * the middleware (`src-ssr/middlewares/seo.ts`) fetches the lists from the
 * API, this builds the XML.
 *
 * Every page is listed once per language the shop offers: the plain address
 * (French, the default) and its `?lang=en` twin, each with the full set of
 * `xhtml:link rel="alternate" hreflang` links (every language and
 * `x-default`), as Google's sitemap format for multilingual pages asks.
 * With one language only, a page is listed once, without alternates.
 *
 * A sitemap file holds at most {@link SITEMAP_MAX_URLS} addresses: when the
 * catalogue would exceed it, the products changed least recently (the API
 * sends them newest first) are left out, never the other pages.
 */
import { DEFAULT_LOCALE, localizedPath, normalizeLocale, type AppLocale } from '../i18n/locale';
import { escapeXml } from './blogRss';

/** The most `<url>` entries one sitemap file may hold (sitemaps.org). */
export const SITEMAP_MAX_URLS = 50_000;

/** A product of `GET /product/sitemap` (the name in the source language). */
export interface SitemapProduct {
  id: string;
  name: string;
  modify_at?: string | null;
}

/** A page known by its address: brand, configuration, article. */
export interface SitemapSlug {
  slug: string;
  modify_at?: string | null;
}

/** A category of `GET /category/sitemap`. */
export interface SitemapCategory {
  id: string;
  modify_at?: string | null;
}

export interface SitemapSources {
  products?: SitemapProduct[];
  categories?: SitemapCategory[];
  brands?: SitemapSlug[];
  packs?: SitemapSlug[];
  /** null: the blog is off (no `/conseils` at all). */
  posts?: SitemapSlug[] | null;
  /** The languages the shop offers (`available_locales`); all when unknown. */
  locales?: readonly string[] | null;
}

interface Page {
  path: string;
  lastmod?: string | null | undefined;
  changefreq: string;
  priority: string;
}

const STATIC_PAGES: Page[] = [
  { path: '/', changefreq: 'daily', priority: '1.0' },
  { path: '/catalogue', changefreq: 'daily', priority: '0.9' },
  { path: '/comment-ca-marche', changefreq: 'monthly', priority: '0.5' },
  { path: '/cgv', changefreq: 'yearly', priority: '0.2' },
  { path: '/mentions-legales', changefreq: 'yearly', priority: '0.2' },
  { path: '/confidentialite', changefreq: 'yearly', priority: '0.2' },
];

const ALL_LOCALES: readonly AppLocale[] = ['fr', 'en'];

/** Same rule as `slugifyProductName` in the app and `product_slug` in the
 *  API (kept in sync by hand). */
export function slugify(name: string): string {
  return name
    .toLowerCase()
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 90);
}

function day(stamp: string | null | undefined): string | null {
  return stamp ? stamp.slice(0, 10) : null;
}

/** The languages to list, the default first; all when none is named. */
function sitemapLocales(available: readonly string[] | null | undefined): AppLocale[] {
  const offered = new Set(
    (available ?? []).map((code) => normalizeLocale(code)).filter((c) => c !== null),
  );
  const locales = offered.size ? ALL_LOCALES.filter((c) => offered.has(c)) : [...ALL_LOCALES];
  return locales.sort((a, b) => Number(b === DEFAULT_LOCALE) - Number(a === DEFAULT_LOCALE));
}

function urlEntries(origin: string, page: Page, locales: AppLocale[]): string[] {
  const href = (code: string) => escapeXml(origin + localizedPath(page.path, code));
  const alternates =
    locales.length > 1
      ? [
          ...locales.map(
            (code) => `<xhtml:link rel="alternate" hreflang="${code}" href="${href(code)}"/>`,
          ),
          `<xhtml:link rel="alternate" hreflang="x-default" href="${href(DEFAULT_LOCALE)}"/>`,
        ].join('')
      : '';
  const lastmod = day(page.lastmod);
  return locales.map(
    (code) =>
      `<url><loc>${href(code)}</loc>${alternates}${lastmod ? `<lastmod>${lastmod}</lastmod>` : ''}<changefreq>${page.changefreq}</changefreq><priority>${page.priority}</priority></url>`,
  );
}

export function buildSitemap(origin: string, sources: SitemapSources = {}): string {
  const base = origin.replace(/\/$/, '');
  const locales = sitemapLocales(sources.locales);
  const brands = sources.brands ?? [];
  const posts = sources.posts ?? null;

  const before: Page[] = [...STATIC_PAGES];
  for (const category of sources.categories ?? []) {
    before.push({
      path: `/catalogue?cat=${encodeURIComponent(category.id)}`,
      lastmod: category.modify_at,
      changefreq: 'daily',
      priority: '0.8',
    });
  }
  const after: Page[] = [];
  // The brand index lists the same brands: there when one is.
  if (brands.length) after.push({ path: '/marques', changefreq: 'weekly', priority: '0.6' });
  for (const brand of brands) {
    after.push({
      path: `/marque/${encodeURIComponent(brand.slug)}`,
      lastmod: brand.modify_at,
      changefreq: 'weekly',
      priority: '0.6',
    });
  }
  for (const pack of sources.packs ?? []) {
    after.push({
      path: `/configuration/${encodeURIComponent(pack.slug)}`,
      lastmod: pack.modify_at,
      changefreq: 'weekly',
      priority: '0.6',
    });
  }
  if (posts !== null) {
    after.push({ path: '/conseils', changefreq: 'weekly', priority: '0.6' });
    for (const post of posts) {
      after.push({
        path: `/conseils/${encodeURIComponent(post.slug)}`,
        lastmod: post.modify_at,
        changefreq: 'monthly',
        priority: '0.6',
      });
    }
  }

  // Products fill what the file has left (newest first, as the API sends them).
  const room = Math.max(
    0,
    Math.floor(SITEMAP_MAX_URLS / locales.length) - before.length - after.length,
  );
  const products: Page[] = (sources.products ?? []).slice(0, room).map((product) => {
    const slug = slugify(product.name);
    return {
      path: `/produit/${encodeURIComponent(product.id)}${slug ? `/${slug}` : ''}`,
      lastmod: product.modify_at,
      changefreq: 'weekly',
      priority: '0.7',
    };
  });

  const urls = [...before, ...products, ...after].flatMap((page) =>
    urlEntries(base, page, locales),
  );
  return (
    '<?xml version="1.0" encoding="UTF-8"?>\n' +
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">\n' +
    `${urls.join('\n')}\n</urlset>\n`
  );
}
