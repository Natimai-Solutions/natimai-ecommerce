/**
 * Pure helpers of the « Conseils » blog (lot 1): the list's address
 * (section and page in the query), the preview token of the admin's link,
 * the SEO texts and the JSON-LD of an article.
 */
import { formatContext, intlLocale } from '@app/utils';
import type { LocationQuery } from 'vue-router';

import type { BlogPost, BlogPostKind } from '@/api/blog';
import { absoluteUrl } from '@/utils/seo';

/** The sections, in the order of the filter. */
export const BLOG_KINDS: readonly BlogPostKind[] = [
  'guide',
  'comparatif',
  'actualite',
  'cas_client',
];

/** Articles per page of the list. */
export const BLOG_PAGE_SIZE = 12;

/** The address of the list. */
export const BLOG_PATH = '/conseils';

/** The address of the RSS feed (lot 3, served by the SSR server). */
export const BLOG_RSS_PATH = '/conseils/rss.xml';

/** The `<link rel="alternate">` that advertises the RSS feed (absolute when
 *  the site URL is known, else the path: a relative href is valid too). */
export function blogFeedLink(title: string): { title: string; href: string } {
  return { title, href: absoluteUrl(BLOG_RSS_PATH) ?? BLOG_RSS_PATH };
}

/** The address of an article. */
export function blogPostPath(slug: string): string {
  return `${BLOG_PATH}/${encodeURIComponent(slug)}`;
}

function first(raw: LocationQuery[string] | undefined): string | null {
  const value = Array.isArray(raw) ? raw[0] : raw;
  return typeof value === 'string' ? value : null;
}

/** The section of `?type=`, null for any other value (all sections). */
export function blogKindFromQuery(query: LocationQuery): BlogPostKind | null {
  const value = first(query['type']);
  return BLOG_KINDS.find((kind) => kind === value) ?? null;
}

/** The last page the API serves (`GET /blog/posts?page=`, at most 1000). */
export const BLOG_MAX_PAGE = 1000;

/** The page of `?page=`: a whole number from 1, else 1; at most
 *  {@link BLOG_MAX_PAGE} (past it the list says the page does not exist). */
export function blogPageFromQuery(query: LocationQuery): number {
  const value = first(query['page']);
  if (!value || !/^\d{1,4}$/.test(value)) return 1;
  return Math.min(BLOG_MAX_PAGE, Math.max(1, Number(value)));
}

/** The query of a list address: no `type` for all sections, no `page` for the first. */
export function blogListQuery(kind: BlogPostKind | null, page: number): Record<string, string> {
  const query: Record<string, string> = {};
  if (kind) query['type'] = kind;
  if (page > 1) query['page'] = String(page);
  return query;
}

/** The canonical path of a list page: the section is kept, the page too
 *  (pages from the second are `noindex` anyway). */
export function blogListPath(kind: BlogPostKind | null, page: number): string {
  const params = new URLSearchParams(blogListQuery(kind, page));
  const search = params.toString();
  return search ? `${BLOG_PATH}?${search}` : BLOG_PATH;
}

/** Number of pages of a list (at least 1). */
export function blogPageCount(total: number, size: number = BLOG_PAGE_SIZE): number {
  return Math.max(1, Math.ceil(total / Math.max(1, size)));
}

/** Only the news show their date (decision of 01/12/2026: a guide is timeless). */
export function blogShowsDate(kind: BlogPostKind): boolean {
  return kind === 'actualite';
}

/** `1 décembre 2026` in the interface's language and the shop's time zone. */
export function formatArticleDate(iso: string | null | undefined): string {
  if (!iso) return '';
  try {
    return new Intl.DateTimeFormat(intlLocale(), {
      timeZone: formatContext().timeZone,
      day: 'numeric',
      month: 'long',
      year: 'numeric',
    }).format(new Date(iso));
  } catch {
    return iso.slice(0, 10);
  }
}

/**
 * The preview token of the admin's link (`#apercu=…`): in the fragment,
 * which the browser never sends to a server (nor to the logs).
 */
export function blogPreviewTokenFromHash(hash: string): string | null {
  const token = new URLSearchParams(hash.replace(/^#/, '')).get('apercu');
  return token ? token : null;
}

/** The title of the search result: the SEO title, else the title. */
export function blogSeoTitle(post: Pick<BlogPost, 'title' | 'seo_title'>): string {
  return post.seo_title?.trim() || post.title;
}

/** The description of the search result: the SEO description, else the excerpt. */
export function blogSeoDescription(post: Pick<BlogPost, 'excerpt' | 'seo_description'>): string {
  return post.seo_description?.trim() || post.excerpt;
}

/**
 * The JSON-LD `BlogPosting` of an article. The author is the shop itself
 * (« L'équipe <boutique> »), the publisher its Organization.
 */
export function blogPostingLd(
  post: Pick<
    BlogPost,
    'title' | 'excerpt' | 'seo_description' | 'cover' | 'published_at' | 'modify_at' | 'lang'
  >,
  context: { url: string; siteUrl: string; shopName: string; logo?: string | null },
): Record<string, unknown> {
  const organization = {
    '@type': 'Organization',
    name: context.shopName,
    url: `${context.siteUrl}/`,
    ...(context.logo ? { logo: { '@type': 'ImageObject', url: context.logo } } : {}),
  };
  return {
    '@context': 'https://schema.org',
    '@type': 'BlogPosting',
    headline: post.title.slice(0, 110),
    description: blogSeoDescription(post),
    mainEntityOfPage: { '@type': 'WebPage', '@id': context.url },
    url: context.url,
    inLanguage: post.lang,
    ...(post.cover ? { image: [post.cover.src] } : {}),
    ...(post.published_at ? { datePublished: post.published_at } : {}),
    ...(post.modify_at || post.published_at
      ? { dateModified: post.modify_at ?? post.published_at }
      : {}),
    author: organization,
    publisher: organization,
  };
}

/**
 * The products an article cites, in its order and with its labels: the
 * cards loaded by `GET /product/by-ids` (a product no longer on sale is
 * missing there, and so here).
 */
export function citedProducts<P extends { id: string }>(
  refs: readonly { product_id: string; label?: string | null }[],
  products: readonly P[],
): { product: P; label: string | null }[] {
  const byId = new Map(products.map((product) => [product.id, product]));
  const out: { product: P; label: string | null }[] = [];
  for (const ref of refs) {
    const product = byId.get(ref.product_id);
    if (product) out.push({ product, label: ref.label?.trim() || null });
  }
  return out;
}

/**
 * The quote block at the end of an article (lot 2): when the article asks
 * for it, the quotes module is on, and the page is not a draft's preview
 * (the server names only a published article in a request).
 */
export function blogShowsQuote(
  post: Pick<BlogPost, 'quote_cta' | 'preview_state'> | null | undefined,
  quotesOn: boolean,
): boolean {
  return !!post && quotesOn && post.quote_cta !== false && !post.preview_state;
}

/** The cited products, one of each, given to the quote request. */
export function blogQuoteItems(
  cited: readonly { product: { id: string; name: string } }[],
): { product_id: string; name: string; quantity: number }[] {
  return cited.map(({ product }) => ({ product_id: product.id, name: product.name, quantity: 1 }));
}
