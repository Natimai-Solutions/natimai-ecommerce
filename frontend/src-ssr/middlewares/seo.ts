/**
 * `robots.txt`, `sitemap.xml` and the blog's RSS feed `/conseils/rss.xml`
 * (blog lot 3), served by the SSR server (R8 / U6).
 *
 * The sitemap (built by `src/utils/sitemap.ts`) lists the public pages, the
 * category pages with products (`GET /category/sitemap`), every product the
 * API shows on the storefront (`GET /product/sitemap`: id, slug, last
 * change), the brands, configurations and articles — each in every language
 * the shop offers, with its `hreflang` alternates; it is rebuilt at most once
 * an hour (every 5 minutes while the API fails to give the products, the
 * categories or the languages: only the default language is listed then). The site origin is `PUBLIC_SITE_URL` (runtime) or
 * `VITE_PUBLIC_SITE_URL` (build), else the request's own host behind the
 * proxy. Private pages (account, cart, checkout, sign-in…) are disallowed.
 */
import { type Request, type Response } from 'express';
import { defineSsrMiddleware } from '#q-app';
import { BLOG_RSS_SIZE, buildBlogRss, type RssPost } from '../../src/utils/blogRss';
import { DEFAULT_LOCALE } from '../../src/i18n/locale';
import {
  buildSitemap,
  type SitemapCategory,
  type SitemapProduct,
  type SitemapSources,
} from '../../src/utils/sitemap';

const PRIVATE_PATHS = [
  '/mon-compte',
  '/panier',
  '/checkout',
  '/connexion',
  '/inscription',
  '/mot-de-passe-oublie',
  '/reinitialiser',
  '/oauth/',
  '/paiement/',
  '/suivi/',
];

const SITEMAP_TTL_MS = 60 * 60 * 1000;
/** A sitemap built while the API failed (products, categories or languages
 *  missing) is kept 5 minutes only, then rebuilt. */
const SITEMAP_RETRY_TTL_MS = 5 * 60 * 1000;
/** The feed is read by aggregators every few minutes: rebuilt at most every
 *  quarter of an hour. */
const RSS_TTL_MS = 15 * 60 * 1000;
const FETCH_TIMEOUT_MS = 15_000;

function siteOrigin(req: Request): string {
  const configured = process.env.PUBLIC_SITE_URL || import.meta.env.VITE_PUBLIC_SITE_URL || '';
  if (configured) return configured.replace(/\/$/, '');
  const proto = (req.headers['x-forwarded-proto'] as string | undefined)?.split(',')[0]?.trim();
  const host = (req.headers['x-forwarded-host'] as string | undefined)?.split(',')[0]?.trim();
  return `${proto || req.protocol}://${host || req.get('host') || 'localhost'}`;
}

function apiBase(): string {
  return (process.env.API_URL || import.meta.env.VITE_API_URL || '').replace(/\/$/, '');
}

/** `GET /api/v1/<endpoint>` as JSON; null when the API refused, failed or
 *  is not configured (a switched-off module answers 404). */
async function fetchJson<T>(endpoint: string): Promise<T | null> {
  const apiUrl = apiBase();
  if (!apiUrl) return null;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const response = await fetch(`${apiUrl}/api/v1/${endpoint}`, { signal: controller.signal });
    if (!response.ok) return null;
    return (await response.json()) as T;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

interface SlugEntry {
  slug: string;
  modify_at?: string | null;
}

/** What the sitemap is built from; `complete` false when a list the shop
 *  always has could not be read (the sitemap is then cached only briefly). */
interface SitemapData {
  sources: SitemapSources;
  complete: boolean;
}

async function fetchSitemapData(): Promise<SitemapData> {
  const [products, categories, brands, packs, posts, config] = await Promise.all([
    fetchJson<{ items?: SitemapProduct[] }>('product/sitemap'),
    // The category pages with products on sale.
    fetchJson<SitemapCategory[]>('category/sitemap'),
    // The brand pages (lot BR): validated sheets with products on sale.
    fetchJson<SlugEntry[]>('brands/sitemap'),
    // The published configurations (lot D1).
    fetchJson<SlugEntry[]>('packs/sitemap'),
    // The blog's articles (« Conseils »); null while the module is off (no
    // `/conseils` in the sitemap then).
    fetchJson<SlugEntry[]>('blog/sitemap'),
    fetchJson<{ available_locales?: string[] }>('system/config'),
  ]);
  return {
    sources: {
      products: products?.items ?? [],
      categories: categories ?? [],
      brands: brands ?? [],
      packs: packs ?? [],
      posts,
      // Unknown languages: the default one only — never `?lang=en`
      // addresses for a shop that may not offer English.
      locales: config ? (config.available_locales ?? null) : [DEFAULT_LOCALE],
    },
    // Brands, configurations and the blog answer 404 while their module is
    // off: their absence is not a failure.
    complete: products !== null && categories !== null && config !== null,
  };
}

interface RssSource {
  posts: RssPost[];
  shopName: string;
  lang: string | null;
}

/**
 * The latest articles and the shop's name; null when the blog is off (the API
 * answers 404) or unreachable. No `Accept-Language`: the API serves the
 * shop's default language, the articles' source texts.
 */
async function fetchRssSource(): Promise<RssSource | null> {
  const [payload, config] = await Promise.all([
    fetchJson<{ items?: RssPost[] }>(`blog/posts?size=${BLOG_RSS_SIZE}`),
    fetchJson<{ shop_name?: string; default_locale?: string }>('system/config'),
  ]);
  if (!payload) return null;
  return {
    posts: payload.items ?? [],
    shopName: config?.shop_name || 'Natimai',
    lang: config?.default_locale ?? null,
  };
}

/**
 * Whether the blog module is on (`GET /system/config`, a small answer): read
 * at every feed request, so a feed built while the blog was on stops at once
 * when the operator switches it off. null when the API cannot be reached.
 */
async function fetchBlogOn(): Promise<boolean | null> {
  const config = await fetchJson<{ modules?: Record<string, boolean> }>('system/config');
  return config ? config.modules?.blog === true : null;
}

export default defineSsrMiddleware(({ app, resolve }) => {
  let cache: { origin: string; body: string; ttl: number; builtAt: number } | null = null;

  app.get(resolve.urlPath('/robots.txt'), (req: Request, res: Response) => {
    const origin = siteOrigin(req);
    const lines = [
      'User-agent: *',
      ...PRIVATE_PATHS.map((path) => `Disallow: ${path}`),
      'Allow: /',
      '',
      `Sitemap: ${origin}/sitemap.xml`,
      '',
    ];
    res.setHeader('Content-Type', 'text/plain; charset=utf-8');
    res.setHeader('Cache-Control', 'public, max-age=3600');
    res.send(lines.join('\n'));
  });

  let rssCache: { origin: string; body: string | null; builtAt: number } | null = null;

  // Before the render middleware: never read as the article « rss.xml »
  // (the API reserves the slug too).
  app.get(resolve.urlPath('/conseils/rss.xml'), async (req: Request, res: Response) => {
    const origin = siteOrigin(req);
    const fresh =
      rssCache !== null &&
      rssCache.origin === origin &&
      Date.now() - rssCache.builtAt <= RSS_TTL_MS;
    // A cached feed is served only while the blog is still on (an
    // unreachable API keeps the cached feed rather than a 404).
    if (fresh && rssCache?.body && (await fetchBlogOn()) === false) rssCache = null;
    if (!rssCache || rssCache.origin !== origin || Date.now() - rssCache.builtAt > RSS_TTL_MS) {
      const source = await fetchRssSource();
      rssCache = {
        origin,
        body: source ? buildBlogRss({ origin, ...source }) : null,
        // A failure is retried at the next request, not cached.
        builtAt: source ? Date.now() : 0,
      };
    }
    if (rssCache.body === null) {
      res.status(404).setHeader('Content-Type', 'text/plain; charset=utf-8');
      res.send('Not found\n');
      return;
    }
    res.setHeader('Content-Type', 'application/rss+xml; charset=utf-8');
    // Short: a proxy keeps the feed at most 5 minutes once the blog is off.
    res.setHeader('Cache-Control', 'public, max-age=300');
    res.send(rssCache.body);
  });

  app.get(resolve.urlPath('/sitemap.xml'), async (req: Request, res: Response) => {
    const origin = siteOrigin(req);
    if (!cache || cache.origin !== origin || Date.now() - cache.builtAt > cache.ttl) {
      const { sources, complete } = await fetchSitemapData();
      cache = {
        origin,
        body: buildSitemap(origin, sources),
        ttl: complete ? SITEMAP_TTL_MS : SITEMAP_RETRY_TTL_MS,
        builtAt: Date.now(),
      };
    }
    res.setHeader('Content-Type', 'application/xml; charset=utf-8');
    res.setHeader('Cache-Control', `public, max-age=${Math.round(cache.ttl / 1000)}`);
    res.send(cache.body);
  });
});
