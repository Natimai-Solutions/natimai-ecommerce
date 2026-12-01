/**
 * The RSS 2.0 feed of the « Conseils » blog (lot 3), served by the SSR server
 * at `/conseils/rss.xml`. Pure: the middleware fetches the latest articles
 * (in the shop's default language, the articles' source texts) and the
 * shop's name, this builds the XML.
 */

/** What the feed needs of an article (a card of `GET /blog/posts`). */
export interface RssPost {
  slug: string;
  title: string;
  excerpt: string;
  published_at?: string | null;
}

/** Articles in the feed. */
export const BLOG_RSS_SIZE = 20;

/** The channel's own texts, in the feed's language (the shop's default). */
const CHANNEL_TEXTS: Record<string, { title: string; description: string }> = {
  fr: {
    title: 'Conseils — {shop}',
    description: 'Guides, comparatifs, actualités et cas clients de l’équipe {shop}.',
  },
  en: {
    title: 'Advice — {shop}',
    description: 'Guides, comparisons, news and case studies from the {shop} team.',
  },
};

export function escapeXml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;');
}

/** RFC 822 date of RSS (`Tue, 01 Dec 2026 08:00:00 GMT`), null when invalid. */
export function rssDate(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? null : date.toUTCString();
}

export function buildBlogRss(input: {
  origin: string;
  shopName: string;
  lang?: string | null;
  posts: readonly RssPost[];
  now?: Date;
}): string {
  const origin = input.origin.replace(/\/$/, '');
  const lang = (input.lang || 'fr').slice(0, 2).toLowerCase();
  const texts = CHANNEL_TEXTS[lang] ?? CHANNEL_TEXTS['fr']!;
  const fill = (template: string) => template.replace('{shop}', input.shopName);
  const latest = input.posts.map((post) => rssDate(post.published_at)).find(Boolean);
  const built = latest ?? (input.now ?? new Date()).toUTCString();
  const items = input.posts.map((post) => {
    const link = `${origin}/conseils/${encodeURIComponent(post.slug)}`;
    const date = rssDate(post.published_at);
    return [
      '<item>',
      `<title>${escapeXml(post.title)}</title>`,
      `<link>${escapeXml(link)}</link>`,
      `<guid isPermaLink="true">${escapeXml(link)}</guid>`,
      `<description>${escapeXml(post.excerpt)}</description>`,
      date ? `<pubDate>${date}</pubDate>` : '',
      '</item>',
    ].join('');
  });
  return [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
    '<channel>',
    `<title>${escapeXml(fill(texts.title))}</title>`,
    `<link>${escapeXml(`${origin}/conseils`)}</link>`,
    `<description>${escapeXml(fill(texts.description))}</description>`,
    `<language>${escapeXml(lang)}</language>`,
    `<lastBuildDate>${built}</lastBuildDate>`,
    `<atom:link href="${escapeXml(`${origin}/conseils/rss.xml`)}" rel="self" type="application/rss+xml"/>`,
    ...items,
    '</channel>',
    '</rss>',
    '',
  ].join('\n');
}
