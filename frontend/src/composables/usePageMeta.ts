import { useMeta } from 'quasar';
import { useRoute } from 'vue-router';

import { NOINDEX, absoluteUrl } from '@/utils/seo';

export interface PageMetaInput {
  /** Document title, already suffixed with the shop name when wanted. */
  title: string;
  description?: string | null;
  /** Private or transactional page: `noindex, nofollow`, no canonical. */
  noindex?: boolean;
  /** With `noindex`: links are still followed (`noindex, follow`), for the
   *  second and later pages of a list. */
  follow?: boolean;
  /** `og:type`: `website` (default) or `article` (a blog post). */
  type?: 'website' | 'article';
  /** `og:title` when it differs from the document title (without the shop name). */
  ogTitle?: string | null;
  /** `og:image`: an absolute image URL (an article's cover). */
  image?: string | null;
  /** `article:published_time` / `article:modified_time` (ISO), articles only. */
  publishedTime?: string | null;
  modifiedTime?: string | null;
  /** Path of the canonical link when it is not the route's path (a query kept). */
  canonicalPath?: string | null;
  /** An RSS feed to advertise (`<link rel="alternate" type="application/rss+xml">`). */
  feed?: { title: string; href: string } | null;
  /** JSON-LD and other scripts (`jsonLd(...)` entries), keyed for `useMeta`. */
  script?: Record<string, Record<string, string>>;
}

type MetaTag = { name?: string; property?: string; content: string };

/**
 * Title, description, Open Graph tags, canonical link (when the public site
 * URL is known) and the `robots` tag of a storefront page (R8 / U6). The
 * callback is reactive, like `useMeta`'s.
 */
export function usePageMeta(input: () => PageMetaInput): void {
  const route = useRoute();
  useMeta(() => {
    const value = input();
    const { title, description, noindex } = value;
    const type = value.type ?? 'website';
    const meta: Record<string, MetaTag> = {
      ogTitle: { property: 'og:title', content: value.ogTitle || title },
      ogType: { property: 'og:type', content: type },
    };
    if (description) {
      meta['description'] = { name: 'description', content: description };
      meta['ogDescription'] = { property: 'og:description', content: description };
    }
    if (value.image) meta['ogImage'] = { property: 'og:image', content: value.image };
    if (type === 'article') {
      if (value.publishedTime) {
        meta['articlePublished'] = {
          property: 'article:published_time',
          content: value.publishedTime,
        };
      }
      if (value.modifiedTime) {
        meta['articleModified'] = {
          property: 'article:modified_time',
          content: value.modifiedTime,
        };
      }
    }
    const link: Record<string, { rel: string; href: string; type?: string; title?: string }> = {};
    if (value.feed) {
      link['feed'] = {
        rel: 'alternate',
        type: 'application/rss+xml',
        title: value.feed.title,
        href: value.feed.href,
      };
    }
    if (noindex) {
      Object.assign(
        meta,
        value.follow ? { robots: { name: 'robots', content: 'noindex, follow' } } : NOINDEX,
      );
    } else {
      const canonical = absoluteUrl(value.canonicalPath || route.path);
      if (canonical) {
        meta['ogUrl'] = { property: 'og:url', content: canonical };
        link['canonical'] = { rel: 'canonical', href: canonical };
      }
    }
    return { title, meta, link, script: value.script ?? {} };
  });
}
