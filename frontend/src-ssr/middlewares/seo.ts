/**
 * `robots.txt`, `sitemap.xml` and the blog's RSS feed `/conseils/rss.xml`
 * (blog lot 3), served by the SSR server (R8 / U6).
 *
 * The sitemap lists the public pages and every product the API shows on the
 * storefront (`GET /product/sitemap`: id, name, last change); it is rebuilt
 * at most once an hour. The site origin is `PUBLIC_SITE_URL` (runtime) or
 * `VITE_PUBLIC_SITE_URL` (build), else the request's own host behind the
 * proxy. Private pages (account, cart, checkout, sign-in…) are disallowed.
 */
import { type Request, type Response } from 'express';
import { defineSsrMiddleware } from '#q-app';
import { BLOG_RSS_SIZE, buildBlogRss, type RssPost } from '../../src/utils/blogRss';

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

const STATIC_PATHS: { path: string; changefreq: string; priority: string }[] = [
  { path: '/', changefreq: 'daily', priority: '1.0' },
  { path: '/catalogue', changefreq: 'daily', priority: '0.9' },
  { path: '/comment-ca-marche', changefreq: 'monthly', priority: '0.5' },
  { path: '/cgv', changefreq: 'yearly', priority: '0.2' },
  { path: '/mentions-legales', changefreq: 'yearly', priority: '0.2' },
  { path: '/confidentialite', changefreq: 'yearly', priority: '0.2' },
];

const SITEMAP_TTL_MS = 60 * 60 * 1000;
/** The feed is read by aggregators every few minutes: rebuilt at most every
 *  quarter of an hour. */
const RSS_TTL_MS = 15 * 60 * 1000;
const FETCH_TIMEOUT_MS = 15_000;

interface SitemapEntry {
  id: string;
  name: string;
  modify_at?: string | null;
}

function siteOrigin(req: Request): string {
  const configured = process.env.PUBLIC_SITE_URL || import.meta.env.VITE_PUBLIC_SITE_URL || '';
  if (configured) return configured.replace(/\/$/, '');
  const proto = (req.headers['x-forwarded-proto'] as string | undefined)?.split(',')[0]?.trim();
  const host = (req.headers['x-forwarded-host'] as string | undefined)?.split(',')[0]?.trim();
  return `${proto || req.protocol}://${host || req.get('host') || 'localhost'}`;
}

/** Same rule as `slugifyProductName` in the app (kept in sync by hand). */
function slugify(name: string): string {
  return name
    .toLowerCase()
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 90);
}

function escapeXml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;');
}

async function fetchProducts(): Promise<SitemapEntry[]> {
  const apiUrl = (process.env.API_URL || import.meta.env.VITE_API_URL || '').replace(/\/$/, '');
  if (!apiUrl) return [];
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const response = await fetch(`${apiUrl}/api/v1/product/sitemap`, { signal: controller.signal });
    if (!response.ok) return [];
    const payload = (await response.json()) as { items?: SitemapEntry[] };
    return payload.items ?? [];
  } catch {
    return []; // the static pages still ship; the next request retries
  } finally {
    clearTimeout(timer);
  }
}

interface BrandEntry {
  slug: string;
  modify_at?: string | null;
}

/** A list of pages by address (brands, configurations, articles); null when
 *  the API refused or failed (a switched-off module answers 404). */
async function fetchSlugList(endpoint: string): Promise<BrandEntry[] | null> {
  const apiUrl = (process.env.API_URL || import.meta.env.VITE_API_URL || '').replace(/\/$/, '');
  if (!apiUrl) return null;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const response = await fetch(`${apiUrl}/api/v1/${endpoint}`, { signal: controller.signal });
    if (!response.ok) return null;
    return (await response.json()) as BrandEntry[];
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

/** A list of pages by address, empty on failure. */
async function fetchSlugs(endpoint: string): Promise<BrandEntry[]> {
  return (await fetchSlugList(endpoint)) ?? [];
}

/** The brand pages (lot BR): validated sheets with products on sale. */
function fetchBrands(): Promise<BrandEntry[]> {
  return fetchSlugs('brands/sitemap');
}

/** The published configurations (lot D1). */
function fetchPacks(): Promise<BrandEntry[]> {
  return fetchSlugs('packs/sitemap');
}

/** The blog's articles (« Conseils »); null while the module is off (no
 *  `/conseils` in the sitemap then). */
function fetchBlogPosts(): Promise<BrandEntry[] | null> {
  return fetchSlugList('blog/sitemap');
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
  const apiUrl = (process.env.API_URL || import.meta.env.VITE_API_URL || '').replace(/\/$/, '');
  if (!apiUrl) return null;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const [postsResponse, configResponse] = await Promise.all([
      fetch(`${apiUrl}/api/v1/blog/posts?size=${BLOG_RSS_SIZE}`, { signal: controller.signal }),
      fetch(`${apiUrl}/api/v1/system/config`, { signal: controller.signal }),
    ]);
    if (!postsResponse.ok) return null;
    const payload = (await postsResponse.json()) as { items?: RssPost[] };
    const config = configResponse.ok
      ? ((await configResponse.json()) as { shop_name?: string; default_locale?: string })
      : {};
    return {
      posts: payload.items ?? [],
      shopName: config.shop_name || 'Natimai',
      lang: config.default_locale ?? null,
    };
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Whether the blog module is on (`GET /system/config`, a small answer): read
 * at every feed request, so a feed built while the blog was on stops at once
 * when the operator switches it off. null when the API cannot be reached.
 */
async function fetchBlogOn(): Promise<boolean | null> {
  const apiUrl = (process.env.API_URL || import.meta.env.VITE_API_URL || '').replace(/\/$/, '');
  if (!apiUrl) return null;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const response = await fetch(`${apiUrl}/api/v1/system/config`, { signal: controller.signal });
    if (!response.ok) return null;
    const config = (await response.json()) as { modules?: Record<string, boolean> };
    return config.modules?.blog === true;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

function buildSitemap(
  origin: string,
  products: SitemapEntry[],
  brands: BrandEntry[] = [],
  packs: BrandEntry[] = [],
  posts: BrandEntry[] | null = null,
): string {
  const urls: string[] = STATIC_PATHS.map(
    ({ path, changefreq, priority }) =>
      `<url><loc>${escapeXml(origin + path)}</loc><changefreq>${changefreq}</changefreq><priority>${priority}</priority></url>`,
  );
  for (const product of products) {
    const slug = slugify(product.name);
    const path = `/produit/${product.id}${slug ? `/${slug}` : ''}`;
    const lastmod = product.modify_at ? product.modify_at.slice(0, 10) : null;
    urls.push(
      `<url><loc>${escapeXml(origin + path)}</loc>${lastmod ? `<lastmod>${lastmod}</lastmod>` : ''}<changefreq>weekly</changefreq><priority>0.7</priority></url>`,
    );
  }
  // The brand index lists the same brands: there when one is.
  if (brands.length) {
    urls.push(
      `<url><loc>${escapeXml(`${origin}/marques`)}</loc><changefreq>weekly</changefreq><priority>0.6</priority></url>`,
    );
  }
  for (const brand of brands) {
    const lastmod = brand.modify_at ? brand.modify_at.slice(0, 10) : null;
    urls.push(
      `<url><loc>${escapeXml(`${origin}/marque/${encodeURIComponent(brand.slug)}`)}</loc>${lastmod ? `<lastmod>${lastmod}</lastmod>` : ''}<changefreq>weekly</changefreq><priority>0.6</priority></url>`,
    );
  }
  for (const pack of packs) {
    const lastmod = pack.modify_at ? pack.modify_at.slice(0, 10) : null;
    urls.push(
      `<url><loc>${escapeXml(`${origin}/configuration/${encodeURIComponent(pack.slug)}`)}</loc>${lastmod ? `<lastmod>${lastmod}</lastmod>` : ''}<changefreq>weekly</changefreq><priority>0.6</priority></url>`,
    );
  }
  if (posts !== null) {
    urls.push(
      `<url><loc>${escapeXml(`${origin}/conseils`)}</loc><changefreq>weekly</changefreq><priority>0.6</priority></url>`,
    );
    for (const post of posts) {
      const lastmod = post.modify_at ? post.modify_at.slice(0, 10) : null;
      urls.push(
        `<url><loc>${escapeXml(`${origin}/conseils/${encodeURIComponent(post.slug)}`)}</loc>${lastmod ? `<lastmod>${lastmod}</lastmod>` : ''}<changefreq>monthly</changefreq><priority>0.6</priority></url>`,
      );
    }
  }
  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls.join('\n')}\n</urlset>\n`;
}

export default defineSsrMiddleware(({ app, resolve }) => {
  let cache: { origin: string; body: string; builtAt: number } | null = null;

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
    if (!cache || cache.origin !== origin || Date.now() - cache.builtAt > SITEMAP_TTL_MS) {
      const [products, brands, packs, posts] = await Promise.all([
        fetchProducts(),
        fetchBrands(),
        fetchPacks(),
        fetchBlogPosts(),
      ]);
      cache = {
        origin,
        body: buildSitemap(origin, products, brands, packs, posts),
        builtAt: Date.now(),
      };
    }
    res.setHeader('Content-Type', 'application/xml; charset=utf-8');
    res.setHeader('Cache-Control', 'public, max-age=3600');
    res.send(cache.body);
  });
});
